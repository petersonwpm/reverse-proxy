# Troubleshooting

Use `proxy_status`, `list_routes`, and `check_route` first when the MCP server is available. They return structured issues and next steps; the CLI commands below are fallbacks and diagnostics.

## First checks

```bash
cd <reverse-proxy-dir>
docker compose ps
docker compose logs --tail=150 traefik
docker inspect reverse-proxy
docker network inspect reverse-proxy
```

Avoid `docker compose down`; do not remove the network or containers to "reset" the proxy.

## Symptoms

### Environment not ready / setup blockers

- **`docker_missing`, `compose_missing`, `docker_daemon_unavailable`** — install/start Docker or fix Docker socket permissions. Do not use `sudo docker` as a workaround.
- **`proxy_container_missing` / `proxy_not_running` / `proxy_start_failed`** — inspect `docker compose config --quiet` and `docker compose logs traefik`, then run `docker compose up -d` for a non-privileged retry. Never run `down`.
- **`proxy_network_missing` / external network error in an app** — start the proxy with `docker compose up -d`; it creates the `reverse-proxy` network. Do not manually create a conflicting network.
- **`certificate_not_ready`, `dynamic_tls_config_missing`** — a fresh checkout lacks ignored `state/` files. Run `setup_proxy_env` or follow `environment-setup.md`. If only one of cert/key exists, stop and ask before overwriting.
- **`certificate_missing_apex`** — warning only; the shared certificate may cover `*.lab.test` without `lab.test`. Use a subdomain, or discuss explicit certificate renewal if apex access is required.
- **`mkcert_ca_untrusted`, `mkcert_ca_missing`** — run `mkcert -install` in a terminal with user approval, then recheck with `proxy_status`; verify with HTTPS without `-k`.
- **`certificate_expiring_soon` / expired** — call `renew_certificate` only with explicit confirmation (it backs up existing files), or obtain user approval for equivalent renewal.

### Hostname does not resolve / resolves incorrectly

- **`hostname_not_resolved`, `host_mapping_missing`** — call `ensure_host_mapping`; apply it with `apply=true` or run the returned command with user approval. Add the exact hostname to `/etc/hosts`, not a wildcard:
  `127.0.0.1 app.lab.test`
- **`hostname_resolves_elsewhere`, `host_mapping_conflict`** — a hosts/DNS entry maps the name to another IP. Do not overwrite it automatically; resolve with the user or choose another hostname under `*.lab.test`.
- **`hostname_resolves_only_to_ipv6_loopback` / `ipv6_loopback_present`** — HTTPS port 443 is bound only to `127.0.0.1`; IPv6 `::1` may fail. Prefer an IPv4 hosts mapping and avoid relying on `localhost`.
- `/etc/hosts` entries require sudo; an MCP `ensure_host_mapping` call that cannot elevate returns `requires_elevation` and a command. Do not block on interactive sudo inside tools.

### Traefik returns 404

- **No matching route** — `list_routes`/`route_not_configured`: check the service has `traefik.enable=true`, a `Host(...)` rule matching the exact hostname, and an `entrypoints` label (`web` or `websecure`).
- **Wrong container or stopped app** — `docker ps` should show the app running. Traefik only reads labels from running containers.
- **Duplicate/colliding names or labels** — `duplicate_router_name` / `duplicate_service_name`: rename routers/services with a unique app prefix. Shared Traefik labels from another lab can otherwise override or merge unexpectedly.
- **Service not on the proxy network** — `container_not_on_proxy_network`: attach the routed service to external network `reverse-proxy` and recreate the app container so the new network attachment takes effect.
- **Check host header** — request the exact hostname (for example `curl -I http://app.lab.test/`); an IP or different hostname does not match `Host(...)`.

### Traefik returns 502 / 503 / 504

- **Wrong internal port** — `loadbalancer.server.port` must be the port inside the container, not the host port. Verify the app is listening on `0.0.0.0:<port>` rather than `127.0.0.1`.
- **Multi-network container** — if the container is on several networks, set `traefik.docker.network=reverse-proxy`; verify with `list_routes` (`network_selection_missing`/`network_selection_mismatch`).
- **App not ready** — inspect application logs and healthcheck; waiting for the app to start resolves transient 503/504 responses.
- **Proxy provider/network mismatch** — ensure the app and Traefik share the `reverse-proxy` network and that the app container was recreated after adding networks.

### TLS errors or browser warnings

- Verify the hostname is covered by the certificate SANs (`*.lab.test` covers one subdomain label, not `lab.test` itself or `a.b.lab.test`).
- Ensure the mkcert CA is trusted (`mkcert -install`) and test with `curl -fsS https://app.lab.test/` or `check_route`.
- `curl -k` only masks the problem; it is not valid verification. Inspect the certificate with `check_route` / `proxy_status` and confirm `state/dynamic/lab.test.yml` points to `/state/certs/lab.test.pem` and `/state/certs/lab.test-key.pem`.
- Remember HTTPS port 443 is published only on `127.0.0.1`; remote interfaces cannot reach HTTPS.

### Connection refused / route unreachable

- `docker inspect reverse-proxy` should show port bindings for `80/tcp` and `443/tcp`. If the container is down or ports are missing, inspect Compose state and logs.
- `check_route` skips HTTP requests for non-loopback addresses to avoid sending traffic elsewhere; fix hostname resolution first.
- Confirm the proxy container is attached to the `reverse-proxy` network and the `reverse-proxy` network exists.

### MCP / environment diagnostics

- `proxy_status` reports Docker availability, Compose config validity, certificate/key validity, CA trust, dynamic config, container state, network membership, ports, and readiness.
- `list_routes` reports all enabled running routes, not just a single app; ignore unrelated labs' warnings unless they affect the target hostname, but fix duplicate names or network-attachment errors on the target service.
- If the MCP server itself fails, check its server logs and run from the project:

  ```bash
  cd <reverse-proxy-dir>/mcp
  uv run reverse-proxy-mcp
  ```

  Protocol output is on stdout; do not print diagnostics to stdout. Use `uv run pytest` to validate unit behavior.
