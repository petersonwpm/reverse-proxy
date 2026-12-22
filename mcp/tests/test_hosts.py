from __future__ import annotations

import socket
from pathlib import Path

import pytest

from reverse_proxy_mcp import hosts


def test_parse_hosts_content():
    content = """
    # comment
    127.0.0.1 localhost
    127.0.0.1 app.lab.test alias.lab.test
    ::1 ipv6.lab.test
    not-an-ip ignored.test
    """
    mapping = hosts.parse_hosts_content(content)
    assert mapping["localhost"] == ["127.0.0.1"]
    assert mapping["app.lab.test"] == ["127.0.0.1"]
    assert mapping["alias.lab.test"] == ["127.0.0.1"]
    assert mapping["ipv6.lab.test"] == ["::1"]
    assert "ignored.test" not in mapping


def test_ensure_host_mapping_dry_run_and_apply(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    hosts_file = tmp_path / "hosts"
    hosts_file.write_text("127.0.0.1 localhost\n", encoding="utf-8")

    real_getaddrinfo = socket.getaddrinfo

    def fake_getaddrinfo(host, port, *args, **kwargs):
        content = hosts_file.read_text(encoding="utf-8")
        mapping = hosts.parse_hosts_content(content)
        if host in mapping:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (mapping[host][0], 0))]
        raise socket.gaierror("not found")

    monkeypatch.setattr(hosts.socket, "getaddrinfo", fake_getaddrinfo)

    dry_run = hosts.ensure_host_mapping("app.lab.test", hosts_path=hosts_file)
    assert dry_run["ok"] is True
    assert dry_run["complete"] is False
    assert dry_run["requires_apply"] is True
    assert "sudo tee -a" in dry_run["required_command"]
    assert "app.lab.test" not in hosts_file.read_text(encoding="utf-8")

    applied = hosts.ensure_host_mapping("app.lab.test", apply=True, hosts_path=hosts_file)
    assert applied["ok"] is True
    assert applied["complete"] is True
    assert applied["applied"] is True
    assert "127.0.0.1 app.lab.test" in hosts_file.read_text(encoding="utf-8")

    repeated = hosts.ensure_host_mapping("app.lab.test", apply=True, hosts_path=hosts_file)
    assert repeated["ok"] is True
    assert repeated["requires_apply"] is False
    assert hosts_file.read_text(encoding="utf-8").count("app.lab.test") == 1

    monkeypatch.setattr(hosts.socket, "getaddrinfo", real_getaddrinfo)


def test_ensure_host_mapping_refuses_conflicting_entry(tmp_path: Path):
    hosts_file = tmp_path / "hosts"
    hosts_file.write_text("10.0.0.5 app.lab.test\n", encoding="utf-8")

    result = hosts.ensure_host_mapping("app.lab.test", apply=True, hosts_path=hosts_file)

    assert result["ok"] is False
    assert result["issues"][0]["code"] == "host_mapping_conflict"
    assert hosts_file.read_text(encoding="utf-8") == "10.0.0.5 app.lab.test\n"
