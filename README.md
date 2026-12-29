# Reverse Proxy

Shared local reverse proxy for development labs, powered by Traefik and Docker Compose.

## Requirements

- Docker Engine
- Docker Compose v2
- `mkcert` for local HTTPS certificates

## Start

```bash
git clone https://github.com/petersonwpm/reverse-proxy.git
cd reverse-proxy
docker compose up -d
```

Check status and logs:

```bash
docker compose ps
docker compose logs -f traefik
```

The proxy exposes HTTP on `web` (port `80`) and HTTPS on `websecure`
(`127.0.0.1:443`). HTTPS uses a shared local certificate managed under the
ignored `state/` directory. A fresh checkout has no certificate or dynamic TLS
configuration yet; the optional MCP server can bootstrap them idempotently, or
follow the setup reference in `skills/reverse-proxy/references/environment-setup.md`.

## Connect a Lab

Start the reverse proxy before starting applications that depend on it.

Add the following network to the lab's `compose.yml`:

```yaml
networks:
  proxy:
    external: true
    name: reverse-proxy
```

Connect the application's HTTP service to this network and configure its
Traefik labels:

```yaml
services:
  app:
    networks:
      - proxy
    labels:
      - traefik.enable=true
      - traefik.docker.network=reverse-proxy
      - traefik.http.routers.app.rule=Host(`app.lab.test`)
      - traefik.http.routers.app.entrypoints=web
      - traefik.http.routers.app.middlewares=app-https-redirect
      - traefik.http.middlewares.app-https-redirect.redirectscheme.scheme=https
      - traefik.http.routers.app-secure.rule=Host(`app.lab.test`)
      - traefik.http.routers.app-secure.entrypoints=websecure
      - traefik.http.routers.app-secure.tls=true
      - traefik.http.routers.app-secure.service=app
      - traefik.http.services.app.loadbalancer.server.port=3000

networks:
  proxy:
    external: true
    name: reverse-proxy
```

Replace `app` in router/service/middleware names, `app.lab.test`, and `3000`
with the application's unique identifier, hostname, and internal port.

Add the exact hostname to `/etc/hosts`:

```text
127.0.0.1 app.lab.test
```

Access the application at `https://app.lab.test`.

## MCP Server (optional)

The `mcp/` directory contains an optional local Model Context Protocol server
that lets AI assistants inspect, bootstrap, and troubleshoot this proxy through
structured tools. Normal Compose usage is unchanged. See
[mcp/README.md](mcp/README.md) for the human guide, safety notes, and tool
overview.

## Agent Skill

The `skills/reverse-proxy/` directory contains an agent skill for integrating
applications with the proxy and diagnosing route, TLS, network, and host issues.
Install it from a local checkout with a skill manager such as `skillctl`:

```bash
skillctl install /path/to/reverse-proxy/skills/reverse-proxy
```

## Notes

- Only containers explicitly enabled through `traefik.enable=true` are exposed.
- Keep databases and other internal services off the proxy network unless they need HTTP routing.
- The `reverse-proxy` network is managed by this Compose project. Stopping the proxy with `docker compose down` may remove the network when no other containers are using it.
- Never commit generated certificates or other runtime files under `state/`.
- The Docker socket is mounted read-only, which does not eliminate the security risks of Docker API access.
