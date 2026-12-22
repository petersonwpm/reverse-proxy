"""Read-only Docker inspection helpers."""

from __future__ import annotations

import json

from .commands import CommandResult, run
from .config import PROXY_CONTAINER, PROXY_NETWORK


def inspect_container(name: str = PROXY_CONTAINER) -> tuple[dict | None, str | None]:
    result = run(["docker", "inspect", name], timeout=10, max_output_chars=None)
    if not result.ok:
        detail = result.error or (result.stderr or "").strip() or "docker inspect failed"
        if "No such object" in detail or "No such container" in detail:
            return None, None
        return None, detail
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        return None, f"invalid docker inspect output: {exc}"
    if not isinstance(payload, list) or not payload:
        return None, None
    return payload[0], None


def summarize_container(raw: dict) -> dict:
    state = raw.get("State") or {}
    config = raw.get("Config") or {}
    network_settings = raw.get("NetworkSettings") or {}
    networks = sorted((network_settings.get("Networks") or {}).keys())
    ports: dict[str, list[str]] = {}
    for container_port, bindings in (network_settings.get("Ports") or {}).items():
        values: list[str] = []
        for binding in bindings or []:
            host_ip = binding.get("HostIp") or "0.0.0.0"
            host_port = binding.get("HostPort") or ""
            values.append(f"{host_ip}:{host_port}")
        ports[container_port] = sorted(values)
    mounts = [
        {
            "type": mount.get("Type"),
            "source": mount.get("Source"),
            "destination": mount.get("Destination"),
            "read_only": not mount.get("RW", False),
        }
        for mount in (raw.get("Mounts") or [])
    ]
    health = state.get("Health") or {}
    return {
        "name": (raw.get("Name") or "").lstrip("/"),
        "image": config.get("Image"),
        "status": state.get("Status"),
        "running": bool(state.get("Running")),
        "restarting": bool(state.get("Restarting")),
        "exit_code": state.get("ExitCode"),
        "started_at": state.get("StartedAt"),
        "health": health.get("Status"),
        "networks": networks,
        "ports": ports,
        "mounts": mounts,
    }


def container_summary(name: str = PROXY_CONTAINER) -> tuple[dict | None, str | None]:
    raw, error = inspect_container(name)
    if error or raw is None:
        return None, error
    return summarize_container(raw), None


def inspect_network(name: str = PROXY_NETWORK) -> tuple[dict | None, str | None]:
    result = run(["docker", "network", "inspect", name], timeout=10, max_output_chars=None)
    if not result.ok:
        detail = result.error or (result.stderr or "").strip() or "docker network inspect failed"
        if "No such network" in detail or "not found" in detail.lower():
            return None, None
        return None, detail
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        return None, f"invalid docker network inspect output: {exc}"
    if not isinstance(payload, list) or not payload:
        return None, None
    raw = payload[0]
    containers = raw.get("Containers") or {}
    return {
        "name": raw.get("Name"),
        "id": raw.get("Id"),
        "driver": raw.get("Driver"),
        "scope": raw.get("Scope"),
        "containers": sorted(
            (entry.get("Name") or name) for name, entry in containers.items()
        ),
    }, None


def running_traefik_containers() -> tuple[list[dict], str | None]:
    result: CommandResult = run(
        [
            "docker",
            "ps",
            "--filter",
            "label=traefik.enable=true",
            "--format",
            "{{.ID}}",
        ],
        timeout=10,
        max_output_chars=None,
    )
    if not result.ok:
        return [], result.error or (result.stderr or "").strip() or "docker ps failed"
    ids = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    if not ids:
        return [], None
    inspected = run(["docker", "inspect", *ids], timeout=20, max_output_chars=None)
    if not inspected.ok:
        return [], inspected.error or (inspected.stderr or "").strip() or "docker inspect failed"
    try:
        payload = json.loads(inspected.stdout)
    except json.JSONDecodeError as exc:
        return [], f"invalid docker inspect output: {exc}"
    if not isinstance(payload, list):
        return [], "unexpected docker inspect output"
    return payload, None
