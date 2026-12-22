"""Certificate inspection, trust checks, and generation."""

from __future__ import annotations

import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.x509.oid import ExtensionOID

from .commands import command_exists, run
from .config import DEFAULT_CERT_NAME, DOMAIN, ProxyPaths

SYSTEM_CA_ANCHOR_DIRS = (
    Path("/usr/local/share/ca-certificates"),
    Path("/usr/local/share/pki/trust/anchors"),
    Path("/etc/pki/trust/anchors"),
)
SYSTEM_CA_BUNDLES = (
    Path("/etc/ssl/certs/ca-certificates.crt"),
    Path("/etc/pki/tls/certs/ca-bundle.crt"),
    Path("/etc/ssl/cert.pem"),
)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _cert_dates(cert: x509.Certificate) -> tuple[datetime, datetime]:
    not_before = getattr(cert, "not_valid_before_utc", None)
    not_after = getattr(cert, "not_valid_after_utc", None)
    if not_before is None:
        not_before = cert.not_valid_before.replace(tzinfo=timezone.utc)
    if not_after is None:
        not_after = cert.not_valid_after.replace(tzinfo=timezone.utc)
    return not_before, not_after


def _name_common_name(name: x509.Name) -> str | None:
    values = name.get_attributes_for_oid(x509.oid.NameOID.COMMON_NAME)
    if values:
        return values[0].value
    return name.rfc4514_string()


def hostname_matches_pattern(hostname: str, pattern: str) -> bool:
    """Match a hostname against an exact or single-label wildcard SAN."""
    host = hostname.lower().rstrip(".")
    candidate = pattern.lower().rstrip(".")
    if candidate == host:
        return True
    if candidate.startswith("*."):
        suffix = candidate[1:]
        if host.endswith(suffix):
            prefix = host[: -len(suffix)]
            return bool(prefix) and "." not in prefix
    return False


def matching_san(hostname: str, san_dns: list[str]) -> str | None:
    for pattern in san_dns:
        if hostname_matches_pattern(hostname, pattern):
            return pattern
    return None


def _inspect_files(cert_file: Path, key_file: Path) -> dict:
    result: dict = {
        "cert_path": str(cert_file),
        "key_path": str(key_file),
        "cert_exists": cert_file.is_file(),
        "key_exists": key_file.is_file(),
        "valid": False,
        "error": None,
        "subject": None,
        "issuer": None,
        "not_before": None,
        "not_after": None,
        "expired": None,
        "days_remaining": None,
        "san_dns": [],
        "key_matches": None,
    }
    if not result["cert_exists"] and not result["key_exists"]:
        result["error"] = "certificate and key are missing"
        return result
    if not result["cert_exists"]:
        result["error"] = "certificate file is missing"
        return result
    if not result["key_exists"]:
        result["error"] = "private key file is missing"
        return result

    try:
        cert = x509.load_pem_x509_certificate(cert_file.read_bytes())
    except Exception as exc:
        result["error"] = f"cannot parse certificate: {exc}"
        return result

    not_before, not_after = _cert_dates(cert)
    now = datetime.now(timezone.utc)
    result.update(
        {
            "subject": _name_common_name(cert.subject),
            "issuer": _name_common_name(cert.issuer),
            "not_before": _iso(not_before),
            "not_after": _iso(not_after),
            "expired": not_after <= now,
            "days_remaining": int((not_after - now).total_seconds() // 86400),
        }
    )

    try:
        san = cert.extensions.get_extension_for_oid(ExtensionOID.SUBJECT_ALTERNATIVE_NAME)
        result["san_dns"] = list(san.value.get_values_for_type(x509.DNSName))
    except x509.ExtensionNotFound:
        result["san_dns"] = []

    try:
        key = serialization.load_pem_private_key(key_file.read_bytes(), password=None)
        cert_pub = cert.public_key().public_bytes(
            serialization.Encoding.DER,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        key_pub = key.public_key().public_bytes(
            serialization.Encoding.DER,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        result["key_matches"] = cert_pub == key_pub
    except Exception as exc:
        result["key_matches"] = False
        result["error"] = f"cannot load private key: {exc}"

    if result["error"] is None and result["key_matches"] is not True:
        result["error"] = "private key does not match certificate"

    result["valid"] = (
        result["error"] is None
        and result["key_matches"] is True
        and not result["expired"]
        and not_before <= now
    )
    if result["valid"] is False and result["error"] is None:
        if not_before > now:
            result["error"] = "certificate is not valid yet"
        elif result["expired"]:
            result["error"] = "certificate is expired"
    return result


def inspect_certificate(paths: ProxyPaths) -> dict:
    data = _inspect_files(paths.cert_file, paths.key_file)
    data["covers_wildcard"] = matching_san(f"probe.{DOMAIN}", data["san_dns"]) is not None
    data["covers_apex"] = matching_san(DOMAIN, data["san_dns"]) is not None
    return data


def _fingerprint(cert: x509.Certificate) -> bytes:
    return cert.fingerprint(hashes.SHA256())


def _find_ca_fingerprint(
    fingerprint: bytes,
) -> tuple[bool, str | None]:
    seen: set[Path] = set()
    for directory in SYSTEM_CA_ANCHOR_DIRS:
        if not directory.is_dir():
            continue
        for path in sorted(directory.rglob("*.crt")):
            if path in seen or not path.is_file():
                continue
            seen.add(path)
            try:
                cert = x509.load_pem_x509_certificate(path.read_bytes())
            except Exception:
                continue
            if _fingerprint(cert) == fingerprint:
                return True, str(path)

    for bundle in SYSTEM_CA_BUNDLES:
        if not bundle.is_file():
            continue
        try:
            certs = x509.load_pem_x509_certificates(bundle.read_bytes())
        except Exception:
            continue
        if any(_fingerprint(cert) == fingerprint for cert in certs):
            return True, str(bundle)
    return False, None


def ca_status() -> dict:
    result: dict = {
        "mkcert_available": command_exists("mkcert"),
        "caroot": None,
        "ca_cert_path": None,
        "ca_exists": False,
        "ca_trusted": False,
        "trust_detail": None,
        "error": None,
    }
    if not result["mkcert_available"]:
        result["error"] = "mkcert is not installed or not on PATH"
        return result

    caroot_result = run(["mkcert", "-CAROOT"], timeout=5)
    if not caroot_result.ok:
        result["error"] = caroot_result.error or caroot_result.stderr.strip()
        return result
    caroot = Path(caroot_result.stdout.strip())
    result["caroot"] = str(caroot)
    root_ca = caroot / "rootCA.pem"
    result["ca_cert_path"] = str(root_ca)
    if not root_ca.is_file():
        result["error"] = "mkcert CA does not exist yet"
        return result
    result["ca_exists"] = True

    try:
        cert = x509.load_pem_x509_certificate(root_ca.read_bytes())
    except Exception as exc:
        result["error"] = f"cannot parse mkcert CA: {exc}"
        return result

    trusted, location = _find_ca_fingerprint(_fingerprint(cert))
    result["ca_trusted"] = trusted
    result["trust_detail"] = location
    return result


def ensure_directories(paths: ProxyPaths) -> list[str]:
    actions: list[str] = []
    for directory in (paths.cert_dir, paths.dynamic_dir):
        if not directory.exists():
            directory.mkdir(parents=True, mode=0o755, exist_ok=True)
            actions.append(f"created directory {directory}")
    return actions


def generate_certificate(
    paths: ProxyPaths,
    *,
    domain: str = DOMAIN,
) -> dict:
    if not command_exists("mkcert"):
        return {"ok": False, "actions": [], "error": "mkcert is not installed or not on PATH"}
    paths.cert_dir.mkdir(parents=True, exist_ok=True)
    command = [
        "mkcert",
        "-cert-file",
        str(paths.cert_file),
        "-key-file",
        str(paths.key_file),
        f"*.{domain}",
        domain,
    ]
    result = run(command, timeout=30)
    if not result.ok:
        for path in (paths.cert_file, paths.key_file):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        return {
            "ok": False,
            "actions": [],
            "error": result.error or result.stderr.strip() or result.stdout.strip(),
        }
    os.chmod(paths.key_file, 0o600)
    os.chmod(paths.cert_file, 0o644)
    return {
        "ok": True,
        "actions": [f"generated certificate for {domain} and *.{domain}"],
        "error": None,
    }


def ensure_initial_certificate(paths: ProxyPaths) -> dict:
    cert_exists = paths.cert_file.exists()
    key_exists = paths.key_file.exists()
    if not cert_exists and not key_exists:
        generated = generate_certificate(paths)
        return {
            "ok": generated["ok"],
            "actions": generated["actions"],
            "issues": (
                []
                if generated["ok"]
                else [
                    {
                        "code": "certificate_generation_failed",
                        "severity": "error",
                        "message": generated["error"] or "mkcert failed",
                        "next_step": "Verify mkcert is installed and can create the local CA.",
                    }
                ]
            ),
        }
    if cert_exists != key_exists:
        return {
            "ok": False,
            "actions": [],
            "issues": [
                {
                    "code": "partial_certificate_state",
                    "severity": "error",
                    "message": "Only one of the certificate or private key exists; refusing to overwrite it.",
                    "next_step": "Inspect state/certs and back up or restore the missing file before retrying.",
                }
            ],
        }
    return {"ok": True, "actions": [], "issues": []}


def ensure_dynamic_tls_config(paths: ProxyPaths) -> dict:
    path = paths.dynamic_tls_file
    if path.exists():
        content = path.read_text(encoding="utf-8", errors="replace")
        expected_cert = f"/state/certs/{DEFAULT_CERT_NAME}.pem"
        expected_key = f"/state/certs/{DEFAULT_CERT_NAME}-key.pem"
        valid = expected_cert in content and expected_key in content
        return {
            "ok": True,
            "created": False,
            "path": str(path),
            "references_expected_certificate": valid,
            "actions": [],
        }
    paths.dynamic_dir.mkdir(parents=True, exist_ok=True)
    content = (
        "tls:\n"
        "  certificates:\n"
        f"    - certFile: /state/certs/{DEFAULT_CERT_NAME}.pem\n"
        f"      keyFile: /state/certs/{DEFAULT_CERT_NAME}-key.pem\n"
    )
    fd, temp_name = tempfile.mkstemp(prefix=".tls-", dir=paths.dynamic_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.chmod(temp_name, 0o644)
        os.replace(temp_name, path)
    finally:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
    return {
        "ok": True,
        "created": True,
        "path": str(path),
        "references_expected_certificate": True,
        "actions": [f"created dynamic TLS configuration {path}"],
    }


def renew_certificate(paths: ProxyPaths, *, domain: str = DOMAIN) -> dict:
    if not command_exists("mkcert"):
        return {
            "ok": False,
            "actions": [],
            "backup_dir": None,
            "error": "mkcert is not installed or not on PATH",
        }
    ensure_directories(paths)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_dir: Path | None = None
    actions: list[str] = []
    if paths.cert_file.exists() or paths.key_file.exists():
        backup_dir = paths.backup_dir / f"certs-{timestamp}"
        backup_dir.mkdir(parents=True, exist_ok=False)
        for source in (paths.cert_file, paths.key_file):
            if source.exists():
                shutil.copy2(source, backup_dir / source.name)
        actions.append(f"backed up existing certificate files to {backup_dir}")

    work_dir = Path(tempfile.mkdtemp(prefix=".renew-", dir=paths.cert_dir))
    temp_cert = work_dir / "cert.pem"
    temp_key = work_dir / "key.pem"
    try:
        result = run(
            [
                "mkcert",
                "-cert-file",
                str(temp_cert),
                "-key-file",
                str(temp_key),
                f"*.{domain}",
                domain,
            ],
            timeout=30,
        )
        if not result.ok:
            return {
                "ok": False,
                "actions": actions,
                "backup_dir": str(backup_dir) if backup_dir else None,
                "error": result.error or result.stderr.strip() or result.stdout.strip(),
            }
        inspected = _inspect_files(temp_cert, temp_key)
        if not inspected["valid"]:
            return {
                "ok": False,
                "actions": actions,
                "backup_dir": str(backup_dir) if backup_dir else None,
                "error": f"generated certificate failed validation: {inspected['error']}",
            }
        os.chmod(temp_key, 0o600)
        os.chmod(temp_cert, 0o644)
        os.replace(temp_key, paths.key_file)
        os.replace(temp_cert, paths.cert_file)
        actions.append(f"replaced certificate for {domain} and *.{domain}")
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)

    return {
        "ok": True,
        "actions": actions,
        "backup_dir": str(backup_dir) if backup_dir else None,
        "error": None,
    }
