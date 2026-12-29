# Reverse Proxy MCP Server

A local [Model Context Protocol](https://modelcontextprotocol.io/) (MCP) server that gives AI assistants safe, structured access to the shared Traefik reverse proxy in this repository.

It is optional. The proxy still works normally with plain `docker compose` commands described in the top-level [README](../README.md); the MCP server simply makes environment setup and route diagnosis easier and less error-prone for agents.

## What it helps with

- Answering “is the reverse proxy environment healthy?” in one call: Docker/Compose availability, certificate validity and key match, mkcert CA trust, dynamic TLS config, container state, network membership, and published ports.
- Bootstrapping a fresh checkout by creating missing `state/` files and starting the proxy, without overwriting existing certificates or configuration.
- Listing Traefik routes discovered from running Docker labels and spotting collisions or containers that are not attached to the shared network.
- Checking a hostname end to end: `/etc/hosts`/DNS resolution, certificate coverage and trust, matching Traefik labels, HTTP status, and verified HTTPS status.
- Adding the required `127.0.0.1 <hostname>` mapping safely, with a dry run by default.
- Renewing the shared local certificate explicitly, with an automatic backup.

## Example requests

Once the server is enabled in an MCP-capable assistant, a human can ask naturally:

- “Check whether the reverse proxy is ready and fix anything missing.”
- “Expose my app at `billing.lab.test` on container port 8000.”
- “Add `billing.lab.test` to my hosts file if it is missing.”
- “Why does `https://billing.lab.test` return a 404 or a TLS error?”
- “List the routes Traefik currently sees.”

The assistant uses the tools below and reports the structured result.

## Tools

| Tool | Purpose | Changes anything? |
| --- | --- | --- |
| `proxy_status` | Full health check of the proxy environment. | No |
| `setup_proxy_env` | Idempotently create missing state files and run `docker compose up -d`. | Yes, additively |
| `renew_certificate` | Replace the shared `lab.test`/`*.lab.test` certificate. Requires `confirm=true`; backs up existing files first. | Yes |
| `list_routes` | Show routers, host rules, entrypoints, TLS flags, ports, networks, and route issues from running containers. | No |
| `check_route` | Test one hostname: resolution, certificate, CA trust, router labels, HTTP, and HTTPS. | No |
| `ensure_host_mapping` | Check or add `127.0.0.1 <hostname>` in `/etc/hosts`. Dry run by default; `apply=true` writes it when safe. | Only with `apply=true` |

All tools return structured data. The important fields are:

- `ok` — whether the tool operation itself succeeded.
- `ready` / `complete` — whether the desired end state was reached.
- `issues` — problems found, each with `code`, `severity` (`error` or `warning`), `message`, and usually `next_step`.
- `actions` — changes actually made by a mutating tool.

An `error` issue blocks readiness; a `warning` is informational or non-blocking for the current request.

## How it works

- The server is a local Python process started by the MCP client over **stdio**. It does not open an HTTP port.
- It locates this repository from its own package path (or `REVERSE_PROXY_ROOT`) and inspects `compose.yml`, `state/`, the running `reverse-proxy` container, and the `reverse-proxy` Docker network.
- It reads Traefik routing information from container labels via `docker inspect`; it does not need the Traefik dashboard/API.
- Certificate parsing and key-match checks use `cryptography`. `mkcert` is used only when generating/renewing certificates.
- Route checks send HTTP/HTTPS GET requests only when the hostname resolves to a loopback address, so diagnostic traffic does not leave the machine.
- DNS resolution is bounded with a timeout so a stalled resolver cannot hang a tool call.
- The server has no arbitrary shell-execution tool and provides no teardown/removal operations.

## Safety and privileged steps

- `setup_proxy_env` never overwrites an existing usable certificate, dynamic config, container, or network.
- `renew_certificate` refuses to run without `confirm=true` and keeps backups under `state/backups/`.
- `ensure_host_mapping` never rewrites conflicting entries. When `/etc/hosts` is not writable, it tries noninteractive `sudo -n` only; it never opens an interactive password prompt. If that fails, it returns the exact command to run yourself.
- System CA trust (`mkcert -install`) is intentionally reported as a user action instead of being run unattended by the server.

## Registration and usage

Clone the repository and register the server with an MCP-capable client (for
example, OpenCode):

```bash
git clone https://github.com/petersonwpm/reverse-proxy.git
cd reverse-proxy/mcp
opencode mcp add reverse-proxy --global -- \
  uv run --directory "$(pwd)" reverse-proxy-mcp
```

If `uv` is not on the client's `PATH`, use its absolute path in the command.
For non-editable installs, set `REVERSE_PROXY_ROOT` to the repository checkout.
The client launches the server automatically; you do not need to start it
manually. If you want to run it directly for troubleshooting, protocol messages
use stdout, so diagnostics must go to stderr.

## Development

From the repository root:

```bash
cd mcp
uv sync --python 3.12
uv run pytest
uv run reverse-proxy-mcp
```

The package lives in `src/reverse_proxy_mcp/`; each tool is registered in `server.py`, with implementation split across `environment.py`, `certificates.py`, `routes.py`, `diagnostics.py`, `hosts.py`, and `docker_client.py`. Tests cover validation, certificate inspection, label parsing, and hosts-file behavior.
