"""MCP server exposing shared reverse-proxy operations and diagnostics."""

from __future__ import annotations

from typing import Annotated, Any, Callable

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from . import certificates, diagnostics as diagnostics_module, environment
from .config import get_paths
from .docker_client import running_traefik_containers
from .hosts import ensure_host_mapping as ensure_host_mapping_impl
from .routes import build_routes
from .validation import issue

mcp = MCPServer(
    "reverse-proxy",
    instructions=(
        "Operate and diagnose the shared local Traefik reverse proxy from the "
        "reverse-proxy project (https://github.com/petersonwpm/reverse-proxy). "
        "Use proxy_status and setup_proxy_env to prepare the environment, "
        "list_routes to inspect configured routes, ensure_host_mapping for "
        "127.0.0.1 host mappings, and check_route to verify an application "
        "route. This server never exposes arbitrary shell execution and does "
        "not remove containers, networks, or project data."
    ),
)


def _guard(function: Callable[..., dict[str, Any]], *args: Any, **kwargs: Any) -> dict[str, Any]:
    try:
        return function(*args, **kwargs)
    except Exception as exc:  # Keep protocol errors structured for the agent.
        return {
            "ok": False,
            "issues": [
                issue(
                    "internal_error",
                    f"{type(exc).__name__}: {exc}",
                    next_step="Check the reverse-proxy MCP server logs and repository state.",
                )
            ],
        }


@mcp.tool(
    annotations=ToolAnnotations(
        title="Proxy status",
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
)
def proxy_status() -> dict[str, Any]:
    """Inspect the complete shared reverse-proxy environment without changing it.

    Returns Docker/Compose prerequisites, certificate and CA trust details,
    dynamic TLS configuration, container/network state, readiness, and issues
    with recommended next steps.
    """
    return _guard(environment.proxy_status)


@mcp.tool(
    annotations=ToolAnnotations(
        title="Setup proxy environment",
        readOnlyHint=False,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
)
def setup_proxy_env() -> dict[str, Any]:
    """Idempotently prepare and start the shared reverse-proxy environment.

    Creates missing state directories, a missing lab.test/*.lab.test
    certificate, and missing dynamic TLS configuration; then runs docker
    compose up -d. It never overwrites an existing certificate, network, or
    container configuration, and never removes anything. Privileged steps such
    as mkcert -install or editing /etc/hosts are returned as next steps instead
    of running interactively.
    """
    return _guard(environment.setup_proxy_env)


@mcp.tool(
    annotations=ToolAnnotations(
        title="Renew shared TLS certificate",
        readOnlyHint=False,
        destructiveHint=True,
        idempotentHint=False,
        openWorldHint=False,
    )
)
def renew_certificate(
    confirm: Annotated[
        bool,
        Field(
            description=(
                "Must be true to replace the shared certificate. Existing files are "
                "backed up under state/backups/ before replacement."
            )
        ),
    ] = False,
) -> dict[str, Any]:
    """Replace the shared lab.test/*.lab.test certificate after explicit confirmation.

    Requires confirm=true because this changes TLS for every routed lab. The
    previous certificate and key are backed up before replacement.
    """
    if confirm is not True:
        return {
            "ok": False,
            "actions": [],
            "issues": [
                issue(
                    "confirmation_required",
                    "Certificate renewal was not confirmed.",
                    next_step="Call renew_certificate with confirm=true only when shared certificate replacement is intended.",
                )
            ],
        }

    def perform() -> dict[str, Any]:
        paths = get_paths()
        actions = certificates.ensure_directories(paths)
        dynamic = certificates.ensure_dynamic_tls_config(paths)
        actions.extend(dynamic["actions"])
        renewal = certificates.renew_certificate(paths)
        actions.extend(renewal["actions"])
        status = environment.proxy_status(paths)
        result: dict[str, Any] = {
            "ok": renewal["ok"],
            "ready": status["ready"],
            "actions": actions,
            "backup_dir": renewal["backup_dir"],
            "certificate": status["certificate"],
            "issues": status["issues"],
        }
        if not renewal["ok"]:
            result["issues"] = [
                issue(
                    "certificate_renewal_failed",
                    renewal["error"] or "certificate renewal failed",
                    next_step="Check mkcert and state/backups before retrying.",
                ),
                *status["issues"],
            ]
        return result

    return _guard(perform)


@mcp.tool(
    annotations=ToolAnnotations(
        title="List Traefik routes",
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
)
def list_routes() -> dict[str, Any]:
    """List Traefik routes inferred from running containers' Docker labels.

    Reports routers, Host rules, entrypoints, TLS flags, service ports, network
    membership, duplicate-name collisions, and likely network-selection issues.
    """
    def inspect() -> dict[str, Any]:
        containers, error = running_traefik_containers()
        if error:
            return {
                "ok": False,
                "issues": [
                    issue(
                        "route_inspection_failed",
                        f"Cannot inspect running Traefik labels: {error}",
                        next_step="Ensure Docker is reachable and the docker CLI works.",
                    )
                ],
                "routes": [],
                "containers": [],
            }
        data = build_routes(containers)
        return {
            "ok": True,
            "count": len(data["routes"]),
            "routes": data["routes"],
            "containers": data["containers"],
            "issues": data["issues"],
        }

    return _guard(inspect)


@mcp.tool(
    annotations=ToolAnnotations(
        title="Check application route",
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
)
def check_route(
    hostname: Annotated[
        str,
        Field(description="Application hostname to test, for example app.lab.test"),
    ],
    path: Annotated[
        str,
        Field(description="HTTP path to request; defaults to /"),
    ] = "/",
) -> dict[str, Any]:
    """Verify hostname resolution, certificate coverage/trust, router labels, and HTTP/HTTPS.

    Sends GET requests only when the hostname resolves to a loopback address.
    Returns structured per-layer checks, matching router labels, issues, and
    next steps instead of raising on connection or TLS failures.
    """
    return _guard(diagnostics_module.check_route, hostname, path)


@mcp.tool(
    annotations=ToolAnnotations(
        title="Ensure host mapping",
        readOnlyHint=False,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
)
def ensure_host_mapping(
    hostname: Annotated[
        str,
        Field(description="Application hostname to map to 127.0.0.1, for example app.lab.test"),
    ],
    apply: Annotated[
        bool,
        Field(
            description=(
                "When false (default), only inspect and return the required command. "
                "When true, append 127.0.0.1 <hostname> to /etc/hosts if missing, "
                "using noninteractive sudo when needed and never prompting."
            )
        ),
    ] = False,
) -> dict[str, Any]:
    """Check or idempotently add an application hostname mapping to /etc/hosts.

    Defaults to a dry run. Never rewrites conflicting mappings, never prompts
    for a password, and returns an exact command when elevated access is needed.
    """
    return _guard(ensure_host_mapping_impl, hostname, apply=apply)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
