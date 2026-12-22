from __future__ import annotations

import json
import sys

from reverse_proxy_mcp.commands import MAX_OUTPUT_CHARS, CommandResult, run


def test_run_clips_output_by_default():
    result = run(
        [sys.executable, "-c", f"print('x' * {MAX_OUTPUT_CHARS + 10})"],
    )

    assert result.ok
    assert result.stdout.endswith("...[truncated]")
    assert len(result.stdout) == MAX_OUTPUT_CHARS + len("\n...[truncated]")


def test_run_can_return_unclipped_output():
    length = MAX_OUTPUT_CHARS + 100
    result = run(
        [sys.executable, "-c", f"print('x' * {length})"],
        max_output_chars=None,
    )

    assert result.ok
    assert len(result.stdout.strip()) == length


def test_running_traefik_containers_keeps_large_inspect_payload(monkeypatch):
    from reverse_proxy_mcp import docker_client

    payload = [
        {
            "Name": f"/app-{index}",
            "Config": {"Labels": {"traefik.enable": "true", "detail": "x" * 1000}},
        }
        for index in range(25)
    ]
    calls: list[tuple[list[str], dict]] = []

    def fake_run(args, **kwargs):
        calls.append((list(args), kwargs))
        if args[:2] == ["docker", "ps"]:
            return CommandResult(args=list(args), returncode=0, stdout="abc123\n")
        return CommandResult(
            args=list(args),
            returncode=0,
            stdout=json.dumps(payload),
        )

    monkeypatch.setattr(docker_client, "run", fake_run)

    containers, error = docker_client.running_traefik_containers()

    assert error is None
    assert len(containers) == len(payload)
    inspect_calls = [kwargs for args, kwargs in calls if args[:2] == ["docker", "inspect"]]
    assert inspect_calls[0]["max_output_chars"] is None
