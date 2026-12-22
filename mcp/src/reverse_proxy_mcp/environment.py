"""Proxy environment inspection and bootstrap."""

from __future__ import annotations

import time

from . import certificates
from .commands import command_exists, run
from .config import PROXY_CONTAINER, PROXY_NETWORK, ProxyPaths, get_paths
from .docker_client import container_summary, inspect_network
from .validation import issue


def _checks(paths: ProxyPaths) -> dict:
    docker_available = command_exists("docker")
    compose_available = False
    compose_version: str | None = None
    compose_error: str | None = None
    daemon_available = False
    daemon_version: str | None = None
    daemon_error: str | None = None
    compose_config_ok: bool | None = None
    compose_config_error: str | None = None

    docker_version: str | None = None
    docker_error: str | None = None
    if docker_available:
        version = run(["docker", "--version"], timeout=5)
        if version.ok:
            docker_version = version.stdout.strip()
        else:
            docker_error = version.error or version.stderr.strip()
        compose = run(["docker", "compose", "version"], timeout=5)
        if compose.ok:
            compose_available = True
            compose_version = compose.stdout.strip()
        else:
            compose_error = compose.error or compose.stderr.strip() or compose.stdout.strip()
        daemon = run(["docker", "info", "--format", "{{.ServerVersion}}"], timeout=8)
        if daemon.ok:
            daemon_available = True
            daemon_version = daemon.stdout.strip()
        else:
            daemon_error = daemon.error or daemon.stderr.strip() or daemon.stdout.strip()
        if compose_available:
            config = run(
                ["docker", "compose", "-f", str(paths.compose_file), "config", "--quiet"],
                timeout=10,
                cwd=paths.root,
            )
            compose_config_ok = config.ok
            if not config.ok:
                compose_config_error = (
                    config.error or config.stderr.strip() or config.stdout.strip()
                )
    else:
        docker_error = "docker is not installed or not on PATH"

    return {
        "docker_available": docker_available,
        "docker_version": docker_version,
        "docker_error": docker_error,
        "compose_available": compose_available,
        "compose_version": compose_version,
        "compose_error": compose_error,
        "daemon_available": daemon_available,
        "daemon_version": daemon_version,
        "daemon_error": daemon_error,
        "compose_config_ok": compose_config_ok,
        "compose_config_error": compose_config_error,
    }


def _dynamic_config_status(paths: ProxyPaths) -> dict:
    path = paths.dynamic_tls_file
    exists = path.is_file()
    references_expected = False
    error: str | None = None
    if exists:
        try:
            content = path.read_text(encoding="utf-8", errors="replace")
            references_expected = (
                f"/state/certs/{paths.cert_file.name}" in content
                and f"/state/certs/{paths.key_file.name}" in content
            )
        except OSError as exc:
            error = str(exc)
    return {
        "path": str(path),
        "exists": exists,
        "references_expected_certificate": references_expected,
        "error": error,
    }


def proxy_status(paths: ProxyPaths | None = None) -> dict:
    paths = paths or get_paths()
    checks = _checks(paths)
    certificate = certificates.inspect_certificate(paths)
    dynamic_config = _dynamic_config_status(paths)
    ca = certificates.ca_status()
    container, container_error = container_summary(PROXY_CONTAINER)
    network, network_error = inspect_network(PROXY_NETWORK)
    issues: list[dict] = []

    if not checks["docker_available"]:
        issues.append(
            issue(
                "docker_missing",
                checks["docker_error"] or "Docker is unavailable.",
                next_step="Install Docker Engine and ensure the docker CLI is on PATH.",
            )
        )
    elif not checks["compose_available"]:
        issues.append(
            issue(
                "compose_missing",
                checks["compose_error"] or "Docker Compose v2 is unavailable.",
                next_step="Install the Docker Compose plugin.",
            )
        )
    elif not checks["daemon_available"]:
        issues.append(
            issue(
                "docker_daemon_unavailable",
                checks["daemon_error"] or "Cannot reach the Docker daemon.",
                next_step="Start Docker or fix permission to access the Docker socket.",
            )
        )

    if checks["compose_config_ok"] is False:
        issues.append(
            issue(
                "compose_config_invalid",
                checks["compose_config_error"] or "docker compose config failed.",
                next_step=f"Run docker compose -f {paths.compose_file} config to inspect the error.",
            )
        )

    if not certificate["valid"]:
        cert_error = certificate["error"] or "certificate is not valid"
        issues.append(
            issue(
                "certificate_not_ready",
                f"Local TLS certificate is not ready: {cert_error}.",
                next_step="Call setup_proxy_env for missing state files, or renew_certificate for an invalid/expired certificate.",
                details={
                    "cert_path": certificate["cert_path"],
                    "key_path": certificate["key_path"],
                },
            )
        )
    else:
        if not certificate["covers_wildcard"]:
            issues.append(
                issue(
                    "certificate_missing_wildcard",
                    "Certificate does not cover *.lab.test.",
                    next_step="Renew the shared certificate with SANs lab.test and *.lab.test.",
                )
            )
        if not certificate["covers_apex"]:
            issues.append(
                issue(
                    "certificate_missing_apex",
                    "Certificate does not cover the apex hostname lab.test.",
                    severity="warning",
                    next_step="Use a subdomain such as app.lab.test, or renew the shared certificate if apex access is required.",
                )
            )
        if (
            certificate["days_remaining"] is not None
            and certificate["days_remaining"] <= 30
        ):
            issues.append(
                issue(
                    "certificate_expiring_soon",
                    f"Certificate expires in {certificate['days_remaining']} days.",
                    severity="warning",
                    next_step="Plan a shared certificate renewal with renew_certificate.",
                )
            )

    if not dynamic_config["exists"]:
        issues.append(
            issue(
                "dynamic_tls_config_missing",
                f"Missing Traefik dynamic TLS configuration: {dynamic_config['path']}.",
                next_step="Call setup_proxy_env to create the missing state files.",
            )
        )
    elif dynamic_config["error"]:
        issues.append(
            issue(
                "dynamic_tls_config_unreadable",
                f"Cannot read {dynamic_config['path']}: {dynamic_config['error']}.",
            )
        )
    elif not dynamic_config["references_expected_certificate"]:
        issues.append(
            issue(
                "dynamic_tls_config_not_referencing_certificate",
                f"{dynamic_config['path']} does not reference the expected certificate and key paths.",
                severity="warning",
                next_step="Verify the dynamic configuration loads /state/certs/lab.test.pem and /state/certs/lab.test-key.pem.",
            )
        )

    if not ca["mkcert_available"]:
        issues.append(
            issue(
                "mkcert_missing",
                ca["error"] or "mkcert is unavailable.",
                next_step="Install mkcert so the local CA and certificate can be created or renewed.",
            )
        )
    elif not ca["ca_exists"]:
        issues.append(
            issue(
                "mkcert_ca_missing",
                ca["error"] or "The mkcert local CA is missing.",
                next_step="Run mkcert -install in a terminal with user approval.",
            )
        )
    elif not ca["ca_trusted"]:
        issues.append(
            issue(
                "mkcert_ca_untrusted",
                "The mkcert local CA is not present in the system trust store.",
                next_step="Run mkcert -install in a terminal with user approval, then recheck.",
            )
        )

    if container_error:
        issues.append(
            issue(
                "container_inspection_failed",
                f"Cannot inspect container {PROXY_CONTAINER}: {container_error}",
            )
        )
    elif container is None:
        issues.append(
            issue(
                "proxy_container_missing",
                f"Container {PROXY_CONTAINER} does not exist.",
                next_step="Call setup_proxy_env or run docker compose up -d in the reverse-proxy repository.",
            )
        )
    else:
        if not container["running"]:
            issues.append(
                issue(
                    "proxy_container_not_running",
                    f"Container {PROXY_CONTAINER} is not running (status: {container['status']}).",
                    next_step="Call setup_proxy_env or run docker compose up -d in the reverse-proxy repository.",
                )
            )
        elif container["health"] == "unhealthy":
            issues.append(
                issue(
                    "proxy_container_unhealthy",
                    f"Container {PROXY_CONTAINER} reports unhealthy.",
                    next_step="Inspect docker compose logs traefik.",
                )
            )
        if PROXY_NETWORK not in container["networks"]:
            issues.append(
                issue(
                    "proxy_container_network_missing",
                    f"Container {PROXY_CONTAINER} is not attached to the '{PROXY_NETWORK}' network.",
                    next_step="Recreate the proxy service with docker compose up -d --force-recreate after inspecting configuration.",
                )
            )
        for required_port in ("80/tcp", "443/tcp"):
            bindings = container["ports"].get(required_port, [])
            if not bindings:
                issues.append(
                    issue(
                        "proxy_port_not_published",
                        f"Container port {required_port} is not published on the host.",
                        next_step="Inspect the ports section of compose.yml and recreate the proxy service.",
                    )
                )
        bindings_443 = container["ports"].get("443/tcp", [])
        if bindings_443 and any(not item.startswith("127.0.0.1:") for item in bindings_443):
            issues.append(
                issue(
                    "https_port_not_loopback_only",
                    f"HTTPS port 443 is published beyond 127.0.0.1: {', '.join(bindings_443)}.",
                    severity="warning",
                    next_step="Keep HTTPS bound to 127.0.0.1 as configured in compose.yml.",
                )
            )

    if network_error:
        issues.append(
            issue(
                "network_inspection_failed",
                f"Cannot inspect network {PROXY_NETWORK}: {network_error}",
            )
        )
    elif network is None:
        issues.append(
            issue(
                "proxy_network_missing",
                f"Docker network '{PROXY_NETWORK}' does not exist.",
                next_step="Call setup_proxy_env or run docker compose up -d in the reverse-proxy repository.",
            )
        )

    ready = not any(item["severity"] == "error" for item in issues)
    return {
        "ok": True,
        "ready": ready,
        "root": str(paths.root),
        "checks": checks,
        "certificate": certificate,
        "ca": ca,
        "dynamic_config": dynamic_config,
        "container": container,
        "network": network,
        "issues": issues,
    }


def _wait_for_proxy(timeout: float = 10.0) -> dict | None:
    deadline = time.monotonic() + timeout
    container: dict | None = None
    while time.monotonic() < deadline:
        container, _ = container_summary(PROXY_CONTAINER)
        if container and container["running"]:
            return container
        time.sleep(0.25)
    return container


def _first_lines(value: str, limit: int = 1200) -> str:
    text = value.strip()
    if len(text) <= limit:
        return text
    return text[:limit] + "\n...[truncated]"


def setup_proxy_env(paths: ProxyPaths | None = None) -> dict:
    paths = paths or get_paths()
    actions: list[str] = []
    setup_issues: list[dict] = []

    checks = _checks(paths)
    if not checks["docker_available"] or not checks["compose_available"]:
        status = proxy_status(paths)
        message = (
            checks["docker_error"]
            or checks["compose_error"]
            or "Docker Engine and Compose v2 are required."
        )
        return {
            "ok": False,
            "ready": False,
            "actions": actions,
            "issues": [
                issue(
                    "docker_prerequisites_missing",
                    message,
                    next_step="Install Docker Engine and Docker Compose v2, then retry.",
                ),
                *status["issues"],
            ],
            "status": status,
        }
    if not checks["daemon_available"]:
        status = proxy_status(paths)
        return {
            "ok": False,
            "ready": False,
            "actions": actions,
            "issues": [
                issue(
                    "docker_daemon_unavailable",
                    checks["daemon_error"] or "Cannot reach the Docker daemon.",
                    next_step="Start Docker or fix access to the Docker socket, then retry.",
                ),
                *status["issues"],
            ],
            "status": status,
        }

    actions.extend(certificates.ensure_directories(paths))

    cert_result = certificates.ensure_initial_certificate(paths)
    actions.extend(cert_result["actions"])
    if not cert_result["ok"]:
        setup_issues.extend(cert_result["issues"])
    if cert_result["ok"]:
        dynamic_result = certificates.ensure_dynamic_tls_config(paths)
        actions.extend(dynamic_result["actions"])

    if not setup_issues:
        compose = run(
            ["docker", "compose", "up", "-d"],
            timeout=90,
            cwd=paths.root,
        )
        if compose.ok:
            actions.append("ran docker compose up -d")
            _wait_for_proxy()
        else:
            detail = _first_lines(
                compose.error or compose.stderr or compose.stdout or "docker compose up -d failed"
            )
            setup_issues.append(
                issue(
                    "proxy_start_failed",
                    f"docker compose up -d failed: {detail}",
                    next_step="Inspect docker compose logs traefik and the Compose configuration.",
                )
            )

    status = proxy_status(paths)
    all_issues = [*setup_issues, *status["issues"]]
    # Avoid repeating the same issue codes/messages from the final status snapshot.
    deduped: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for item in all_issues:
        key = (item.get("code", ""), item.get("message", ""))
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)
    return {
        "ok": status["ready"] and not setup_issues,
        "ready": status["ready"] and not setup_issues,
        "actions": actions,
        "issues": deduped,
        "status": status,
    }
