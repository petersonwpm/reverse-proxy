---
name: reverse-proxy
description: Integrate a local Docker Compose application with the shared Traefik reverse proxy project (petersonwpm/reverse-proxy), including preparing the proxy environment, configuring HTTP/HTTPS routes and hostnames, and verifying access. Use when exposing a lab/app through Traefik, adding Traefik labels, troubleshooting proxy/TLS/network/host issues, or setting up the local reverse-proxy environment. Do not use for production reverse proxies or unrelated web servers.
---

# Reverse Proxy

Use the shared Traefik proxy from the `reverse-proxy` project
(https://github.com/petersonwpm/reverse-proxy) to expose local Docker Compose
applications over HTTP and HTTPS. Treat the proxy repository and its
`reverse-proxy` Docker network as shared infrastructure used by multiple labs.

## Boundaries

- Integrate applications by editing the **target application's** Compose file. Do not add application routes to the reverse-proxy repository's `compose.yml`.
- Never run `docker compose down` in the reverse-proxy checkout, remove the `reverse-proxy` network, or delete `state/`. Stopping the proxy can remove the shared network and disrupt other labs.
- Attach only the HTTP-facing service to the proxy network. Keep databases, queues, workers, and other internal services private.
- Use unique router, service, and middleware names prefixed with the application identifier; Traefik names are shared across all containers.
- Do not overwrite or renew the shared certificate unless the task requires it and the user is aware it affects every HTTPS route. `renew_certificate` requires explicit confirmation and makes a backup.
- Never use `curl -k` as proof that HTTPS is correctly configured. Fix certificate coverage or CA trust instead.
- Ask for user authorization before privileged host changes such as editing `/etc/hosts` or running `mkcert -install`.

## Environment facts

- Repository: https://github.com/petersonwpm/reverse-proxy (local checkout configurable through `REVERSE_PROXY_ROOT`)
- Compose container: `reverse-proxy`
- Shared external Docker network: `reverse-proxy`
- HTTP entrypoint: `web` on port `80` (published on all interfaces)
- HTTPS entrypoint: `websecure` on port `443` (published only on `127.0.0.1`)
- Local certificate: `state/certs/lab.test.pem` with key `state/certs/lab.test-key.pem`; dynamic config `state/dynamic/lab.test.yml`
- Standard hostname pattern: `<app>.lab.test`
- The live certificate may cover `*.lab.test` without covering the apex `lab.test`. Prefer subdomains.
- `state/` is runtime-local and ignored by Git. A fresh checkout has no certificate or dynamic config.
- `/etc/hosts` must map the exact hostname to `127.0.0.1`; wildcards are not supported. Do not rely on `localhost`, which may resolve to `::1` while port 443 listens only on IPv4 loopback.

## MCP tools

When the `reverse-proxy` MCP server is configured, prefer its structured tools:

- `proxy_status` — inspect prerequisites, state files, certificate/CA, container, network, and readiness.
- `setup_proxy_env` — idempotently create missing state files and start the proxy.
- `renew_certificate` — replace the shared certificate only with `confirm=true`.
- `list_routes` — inspect routers inferred from running container labels and detect collisions/network issues.
- `ensure_host_mapping` — dry-run or apply an idempotent `127.0.0.1 <hostname>` mapping.
- `check_route` — verify host resolution, certificate coverage/trust, router labels, and HTTP/HTTPS end to end.

Read the returned structured fields (`ok`, `ready`, `complete`, `issues`, `next_steps`) instead of relying only on whether the tool call succeeded. If the MCP server is unavailable, use the CLI equivalents in the references.

See `references/mcp-tools.md` for exact inputs, outputs, issue codes, and safe decision rules for every MCP tool.

## Workflow

1. **Inspect the target application.** Identify its Compose file, the container that serves HTTP, its internal listening port, its existing networks/ports, and the desired hostname. Use `<app>.lab.test` unless the user specifies another hostname.
2. **Ensure the proxy environment is ready.**
   - Call `proxy_status`. If not ready, call `setup_proxy_env`.
   - Follow `next_steps` for missing Docker/mkcert, untrusted CA (`mkcert -install`), or other blockers.
   - See `references/environment-setup.md`.
3. **Configure the application Compose file.**
   - Add the external network named `reverse-proxy`.
   - Attach only the routed HTTP service to it.
   - Add unique `traefik.*` labels for the hostname and internal container port.
   - Prefer the HTTPS template with an HTTP redirect. See `references/app-integration.md`.
   - Update application-level URL/trusted-host/forwarded-header settings if needed.
4. **Ensure the hostname resolves locally.**
   - Call `ensure_host_mapping` with the hostname. It is a dry run by default.
   - Apply with `apply=true` when appropriate, or run the returned command in a terminal with user approval if elevation is required.
   - Never rewrite an existing conflicting mapping automatically.
5. **Start or recreate the application.**
   - Run `docker compose config` and then `docker compose up -d` in the application directory.
   - Do not restart Traefik for label-only changes; its Docker provider discovers them.
6. **Verify end to end.**
   - Call `check_route` for the hostname and a meaningful path, or run the curl checks from `references/app-integration.md`.
   - A route is ready when host resolution, certificate coverage/trust, router labels, and the expected HTTP/HTTPS responses all succeed.
   - Diagnose failures with `references/troubleshooting.md`; do not report success from `docker compose up` alone.
7. **Report** the URL, changed application files, hostname mapping status, verification result, and any remaining warning such as missing apex certificate coverage.

## References

- Read `references/environment-setup.md` for proxy startup, state/certificate bootstrap, CA trust, host mapping, and smoke testing.
- Read `references/app-integration.md` before editing an application's Compose or proxy-related settings.
- Read `references/troubleshooting.md` when a route is missing, returns an error, or fails TLS/connection checks.
- Read `references/mcp-tools.md` for the MCP tool contract, output fields, issue codes, and safe response rules.
