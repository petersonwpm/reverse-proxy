from __future__ import annotations

import pytest
from conftest import write_self_signed_cert

from reverse_proxy_mcp.certificates import (
    ensure_dynamic_tls_config,
    hostname_matches_pattern,
    inspect_certificate,
    matching_san,
)


@pytest.mark.parametrize(
    ("hostname", "pattern", "expected"),
    [
        ("app.lab.test", "*.lab.test", True),
        ("app.lab.test", "app.lab.test", True),
        ("lab.test", "*.lab.test", False),
        ("a.b.lab.test", "*.lab.test", False),
        ("other.test", "*.lab.test", False),
    ],
)
def test_hostname_matches_pattern(hostname, pattern, expected):
    assert hostname_matches_pattern(hostname, pattern) is expected


def test_matching_san_prefers_cover():
    assert matching_san("app.lab.test", ["lab.test", "*.lab.test"]) == "*.lab.test"
    assert matching_san("missing.local", ["lab.test", "*.lab.test"]) is None


def test_inspect_certificate_valid(proxy_paths):
    write_self_signed_cert(proxy_paths.cert_file, proxy_paths.key_file)

    result = inspect_certificate(proxy_paths)

    assert result["valid"] is True
    assert result["key_matches"] is True
    assert result["covers_wildcard"] is True
    assert result["covers_apex"] is True
    assert result["expired"] is False
    assert result["days_remaining"] > 0


def test_inspect_certificate_detects_expired(proxy_paths):
    write_self_signed_cert(proxy_paths.cert_file, proxy_paths.key_file, expired=True)

    result = inspect_certificate(proxy_paths)

    assert result["valid"] is False
    assert result["expired"] is True


def test_inspect_certificate_detects_key_mismatch(proxy_paths):
    write_self_signed_cert(proxy_paths.cert_file, proxy_paths.key_file)
    other_key = proxy_paths.key_file.with_name("other-key.pem")
    write_self_signed_cert(proxy_paths.cert_dir / "other.pem", other_key)
    proxy_paths.key_file.write_bytes(other_key.read_bytes())

    result = inspect_certificate(proxy_paths)

    assert result["valid"] is False
    assert result["key_matches"] is False


def test_inspect_certificate_reports_missing(proxy_paths):
    result = inspect_certificate(proxy_paths)

    assert result["valid"] is False
    assert "missing" in result["error"]


def test_ensure_dynamic_tls_config_creates_without_overwriting(proxy_paths):
    first = ensure_dynamic_tls_config(proxy_paths)
    assert first["created"] is True
    assert first["references_expected_certificate"] is True
    assert proxy_paths.dynamic_tls_file.is_file()

    proxy_paths.dynamic_tls_file.write_text("custom: true\n", encoding="utf-8")
    second = ensure_dynamic_tls_config(proxy_paths)
    assert second["created"] is False
    assert second["references_expected_certificate"] is False
    assert proxy_paths.dynamic_tls_file.read_text(encoding="utf-8") == "custom: true\n"
