"""Input validation and issue formatting shared by MCP tools."""

from __future__ import annotations

import ipaddress
import re

_HOSTNAME_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


def normalize_hostname(value: str) -> tuple[str | None, str | None]:
    """Return (normalized_hostname, error_message)."""
    if not isinstance(value, str) or not value.strip():
        return None, "hostname must be a non-empty string"
    hostname = value.strip().lower().rstrip(".")
    if len(hostname) > 253:
        return None, "hostname exceeds 253 characters"
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        pass
    else:
        return None, "hostname must be a DNS name, not an IP address"
    if hostname == "localhost":
        return None, "use the application's hostname instead of localhost"
    labels = hostname.split(".")
    if len(labels) < 2:
        return None, "hostname must contain at least two labels (for example app.lab.test)"
    for label in labels:
        if not label or len(label) > 63 or not _HOSTNAME_LABEL.fullmatch(label):
            return None, f"invalid DNS label in hostname: {label!r}"
    return hostname, None


def normalize_path(value: str) -> tuple[str | None, str | None]:
    if value is None:
        return "/", None
    if not isinstance(value, str):
        return None, "path must be a string"
    path = value or "/"
    if not path.startswith("/"):
        return None, "path must start with '/'"
    if len(path) > 2048:
        return None, "path is too long"
    if any(ord(char) < 32 or ord(char) == 127 for char in path):
        return None, "path must not contain control characters"
    return path, None


def issue(
    code: str,
    message: str,
    *,
    severity: str = "error",
    next_step: str | None = None,
    details: dict | None = None,
) -> dict:
    item = {"code": code, "severity": severity, "message": message}
    if next_step:
        item["next_step"] = next_step
    if details:
        item["details"] = details
    return item
