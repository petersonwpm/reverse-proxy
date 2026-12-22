# Reverse Proxy MCP Server

Local stdio MCP server for operating and diagnosing the shared Traefik proxy in the parent repository.

## Tools

- `proxy_status` — read-only environment readiness and diagnostics.
- `setup_proxy_env` — idempotently create missing state and start the proxy.
- `renew_certificate` — replace the shared certificate after explicit confirmation, with backup.
- `list_routes` — inspect Traefik routes from running container labels.
- `check_route` — verify host resolution, TLS certificate/trust, labels, HTTP and HTTPS.
- `ensure_host_mapping` — dry-run or idempotently add a `127.0.0.1` hosts entry.

## Development

```bash
cd ~/labs/reverse-proxy/mcp
uv sync --python 3.12
uv run pytest
uv run reverse-proxy-mcp
```

Do not write diagnostics to stdout; stdio is the MCP transport. The server never exposes arbitrary shell execution and never removes containers, networks or data.

## OpenCode registration

```bash
opencode mcp add reverse-proxy --global -- \
  /home/williams/.local/bin/uv run \
  --directory /home/williams/labs/reverse-proxy/mcp \
  reverse-proxy-mcp
```
