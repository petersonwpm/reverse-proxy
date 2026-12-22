"""Repository paths and shared constants."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DOMAIN = "lab.test"
PROXY_CONTAINER = "reverse-proxy"
PROXY_NETWORK = "reverse-proxy"
DEFAULT_CERT_NAME = DOMAIN


def _find_repo_root(start: Path) -> Path | None:
    for candidate in (start, *start.parents):
        if (candidate / "compose.yml").is_file():
            return candidate
    return None


def repo_root() -> Path:
    """Locate the reverse-proxy repository without relying on the caller's cwd."""
    override = os.environ.get("REVERSE_PROXY_ROOT")
    if override:
        return Path(override).expanduser().resolve()

    package_file = Path(__file__).resolve()
    for start in (package_file.parent, Path.cwd().resolve()):
        root = _find_repo_root(start)
        if root is not None:
            return root

    raise RuntimeError(
        "Could not locate the reverse-proxy repository; set REVERSE_PROXY_ROOT"
    )


@dataclass(frozen=True)
class ProxyPaths:
    root: Path

    @property
    def compose_file(self) -> Path:
        return self.root / "compose.yml"

    @property
    def state_dir(self) -> Path:
        return self.root / "state"

    @property
    def cert_dir(self) -> Path:
        return self.state_dir / "certs"

    @property
    def dynamic_dir(self) -> Path:
        return self.state_dir / "dynamic"

    @property
    def cert_file(self) -> Path:
        return self.cert_dir / f"{DEFAULT_CERT_NAME}.pem"

    @property
    def key_file(self) -> Path:
        return self.cert_dir / f"{DEFAULT_CERT_NAME}-key.pem"

    @property
    def dynamic_tls_file(self) -> Path:
        return self.dynamic_dir / f"{DEFAULT_CERT_NAME}.yml"

    @property
    def backup_dir(self) -> Path:
        return self.state_dir / "backups"


def get_paths() -> ProxyPaths:
    return ProxyPaths(repo_root())
