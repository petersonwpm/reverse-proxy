"""/etc/hosts inspection and safe, idempotent mapping updates."""

from __future__ import annotations

import ipaddress
import shlex
import socket
import subprocess
import threading
from pathlib import Path

from .validation import issue, normalize_hostname

DEFAULT_HOSTS_PATH = Path("/etc/hosts")
RESOLUTION_TIMEOUT_SECONDS = 2.0


def _resolve_hostname(
    hostname: str, timeout: float = RESOLUTION_TIMEOUT_SECONDS
) -> tuple[list[str], str | None]:
    """Resolve with a deadline so a stalled DNS server cannot block the MCP call."""
    addresses: list[str] = []
    error: str | None = None

    def worker() -> None:
        nonlocal error
        try:
            infos = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
        except OSError as exc:
            error = str(exc)
            return
        for info in infos:
            address = info[4][0]
            if address not in addresses:
                addresses.append(address)

    thread = threading.Thread(target=worker, name="reverse-proxy-resolve", daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        return [], f"name resolution timed out after {timeout:g}s"
    return addresses, error


def parse_hosts_content(content: str) -> dict[str, list[str]]:
    """Return hostname -> IPs mapping from hosts-file text."""
    mapping: dict[str, list[str]] = {}
    for raw_line in content.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        address = parts[0]
        try:
            ipaddress.ip_address(address)
        except ValueError:
            continue
        for token in parts[1:]:
            hostname = token.strip().lower().rstrip(".")
            if not hostname:
                continue
            addresses = mapping.setdefault(hostname, [])
            if address not in addresses:
                addresses.append(address)
    return mapping


def hosts_file_ips(hostname: str, hosts_path: Path = DEFAULT_HOSTS_PATH) -> tuple[list[str], str | None]:
    try:
        content = hosts_path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return [], str(exc)
    return parse_hosts_content(content).get(hostname, []), None


def _is_loopback(address: str) -> bool:
    try:
        return ipaddress.ip_address(address).is_loopback
    except ValueError:
        return False


def _is_ipv4_loopback(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return ip.version == 4 and ip.is_loopback


def lookup_hostname(
    hostname: str,
    *,
    hosts_path: Path = DEFAULT_HOSTS_PATH,
) -> dict:
    """Inspect hosts-file and resolver state for a hostname."""
    file_ips, file_error = hosts_file_ips(hostname, hosts_path)
    resolved, resolver_error = _resolve_hostname(hostname)
    resolved.sort()
    has_ipv4_loopback = any(_is_ipv4_loopback(address) for address in resolved)
    has_ipv6_loopback = any(
        ":" in address and _is_loopback(address) for address in resolved
    )
    has_non_loopback = any(not _is_loopback(address) for address in resolved)
    if has_non_loopback:
        status = "wrong_address"
    elif has_ipv4_loopback:
        status = "ok"
    elif has_ipv6_loopback:
        status = "ipv6_only"
    else:
        status = "unresolved"

    return {
        "hostname": hostname,
        "hosts_path": str(hosts_path),
        "hosts_file_ips": file_ips,
        "hosts_file_error": file_error,
        "resolved_ips": resolved,
        "resolver_error": resolver_error,
        "has_ipv4_loopback": has_ipv4_loopback,
        "has_ipv6_loopback": has_ipv6_loopback,
        "has_non_loopback": has_non_loopback,
        "status": status,
    }


def _append_host_mapping(
    hostname: str, *, hosts_path: Path
) -> tuple[bool, bool, str | None]:
    """Append a mapping. Returns (ok, used_sudo, error)."""
    try:
        content = hosts_path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return False, False, f"cannot read {hosts_path}: {exc}"
    prefix = "" if not content or content.endswith("\n") else "\n"
    line = f"{prefix}127.0.0.1 {hostname}\n"
    try:
        with hosts_path.open("a", encoding="utf-8") as handle:
            handle.write(line)
        return True, False, None
    except PermissionError:
        pass
    except OSError as exc:
        return False, False, str(exc)

    try:
        completed = subprocess.run(
            ["sudo", "-n", "tee", "-a", str(hosts_path)],
            input=line,
            text=True,
            capture_output=True,
            timeout=5,
            check=False,
        )
    except FileNotFoundError:
        return False, False, "sudo is not available"
    except subprocess.TimeoutExpired:
        return False, True, "sudo timed out"
    except OSError as exc:
        return False, True, str(exc)
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        return (
            False,
            True,
            detail or f"sudo exited with status {completed.returncode}",
        )
    return True, True, None


def ensure_host_mapping(
    hostname_input: str,
    *,
    apply: bool = False,
    hosts_path: Path = DEFAULT_HOSTS_PATH,
) -> dict:
    hostname, error = normalize_hostname(hostname_input)
    if error or hostname is None:
        return {
            "ok": False,
            "hostname": hostname_input,
            "hosts_path": str(hosts_path),
            "complete": False,
            "requires_apply": False,
            "applied": False,
            "actions": [],
            "issues": [
                issue(
                    "invalid_hostname",
                    error or "invalid hostname",
                    next_step="Use a DNS hostname such as app.lab.test.",
                )
            ],
        }

    required_command = (
        f"printf '127.0.0.1 {shlex.quote(hostname)}\\n' | "
        f"sudo tee -a {shlex.quote(str(hosts_path))}"
    )
    issues: list[dict] = []
    actions: list[str] = []

    mapped_ips, _ = hosts_file_ips(hostname, hosts_path)
    non_loopback_hosts = [
        address for address in mapped_ips if not _is_loopback(address)
    ]
    if non_loopback_hosts:
        issues.append(
            issue(
                "host_mapping_conflict",
                f"{hostname} is already mapped to {', '.join(non_loopback_hosts)} in {hosts_path}.",
                next_step="Resolve the conflicting hosts entry manually; the tool will not rewrite it.",
            )
        )
        return {
            "ok": False,
            "hostname": hostname,
            "hosts_path": str(hosts_path),
            "complete": False,
            "requires_apply": False,
            "applied": False,
            "actions": [],
            "issues": issues,
            "resolution": {
                "hostname": hostname,
                "hosts_file_ips": mapped_ips,
                "resolved_ips": mapped_ips,
                "status": "wrong_address",
            },
        }

    resolution = lookup_hostname(hostname, hosts_path=hosts_path)

    if resolution["status"] == "wrong_address":
        issues.append(
            issue(
                "hostname_resolves_elsewhere",
                f"{hostname} resolves to non-loopback address(es): "
                f"{', '.join(resolution['resolved_ips'])}.",
                next_step="Remove or override that DNS/hosts mapping before routing through the local proxy.",
            )
        )
        return {
            "ok": False,
            "hostname": hostname,
            "hosts_path": str(hosts_path),
            "complete": False,
            "requires_apply": False,
            "applied": False,
            "actions": [],
            "issues": issues,
            "resolution": resolution,
        }

    if resolution["status"] == "ok":
        if resolution["has_ipv6_loopback"]:
            issues.append(
                issue(
                    "ipv6_loopback_present",
                    f"{hostname} also resolves to ::1, but HTTPS port 443 is bound to 127.0.0.1 only.",
                    severity="warning",
                    next_step="Prefer the 127.0.0.1 mapping; remove an unnecessary ::1 hosts entry if clients fail.",
                )
            )
        return {
            "ok": True,
            "hostname": hostname,
            "hosts_path": str(hosts_path),
            "complete": True,
            "requires_apply": False,
            "applied": False,
            "actions": [],
            "issues": issues,
            "resolution": resolution,
            "required_command": None,
        }

    if not apply:
        issues.append(
            issue(
                "host_mapping_missing",
                f"{hostname} does not resolve to 127.0.0.1.",
                severity="warning",
                next_step=required_command,
            )
        )
        return {
            "ok": True,
            "hostname": hostname,
            "hosts_path": str(hosts_path),
            "complete": False,
            "requires_apply": True,
            "applied": False,
            "actions": [],
            "issues": issues,
            "resolution": resolution,
            "required_command": required_command,
        }

    added, used_sudo, append_error = _append_host_mapping(
        hostname, hosts_path=hosts_path
    )
    if not added:
        issues.append(
            issue(
                "host_mapping_requires_elevation",
                f"Could not update {hosts_path}: {append_error}",
                next_step=f"Run this command in a terminal with user approval: {required_command}",
            )
        )
        return {
            "ok": False,
            "hostname": hostname,
            "hosts_path": str(hosts_path),
            "complete": False,
            "requires_apply": True,
            "requires_elevation": True,
            "applied": False,
            "actions": [],
            "issues": issues,
            "resolution": resolution,
            "required_command": required_command,
        }

    actions.append(
        f"added '127.0.0.1 {hostname}' to {hosts_path}"
        + (" using noninteractive sudo" if used_sudo else "")
    )
    updated = lookup_hostname(hostname, hosts_path=hosts_path)
    if updated["status"] != "ok":
        issues.append(
            issue(
                "hostname_resolution_not_refreshed",
                f"The mapping was added, but {hostname} currently resolves to "
                f"{updated['resolved_ips'] or 'nothing'}.",
                severity="warning",
                next_step="Recheck once resolver caches refresh, or verify /etc/nsswitch.conf.",
            )
        )
    return {
        "ok": True,
        "hostname": hostname,
        "hosts_path": str(hosts_path),
        "complete": updated["status"] == "ok",
        "requires_apply": False,
        "applied": True,
        "actions": actions,
        "issues": issues,
        "resolution": updated,
        "required_command": None,
    }
