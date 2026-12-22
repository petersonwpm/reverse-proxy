from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from reverse_proxy_mcp.config import ProxyPaths


def write_self_signed_cert(
    cert_file: Path,
    key_file: Path,
    *,
    dns_names: list[str] | None = None,
    expired: bool = False,
) -> None:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "lab.test")])
    now = datetime.now(timezone.utc)
    not_before = now - timedelta(days=2)
    not_after = now - timedelta(days=1) if expired else now + timedelta(days=30)
    builder = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(not_before)
        .not_valid_after(not_after)
    )
    names = dns_names if dns_names is not None else ["lab.test", "*.lab.test"]
    builder = builder.add_extension(
        x509.SubjectAlternativeName([x509.DNSName(value) for value in names]),
        critical=False,
    )
    cert = builder.sign(key, hashes.SHA256())
    cert_file.parent.mkdir(parents=True, exist_ok=True)
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )


@pytest.fixture
def proxy_paths(tmp_path: Path) -> ProxyPaths:
    root = tmp_path / "reverse-proxy"
    (root / "state" / "certs").mkdir(parents=True)
    (root / "state" / "dynamic").mkdir(parents=True)
    (root / "compose.yml").write_text("services: {}\n", encoding="utf-8")
    return ProxyPaths(root)
