# Reverse Proxy

Shared local reverse proxy for development labs, powered by Traefik and Docker Compose.

## Requirements

- Docker Engine
- Docker Compose v2

## Start

```bash
docker compose up -d
```

Check status and logs:

```bash
docker compose ps
docker compose logs -f traefik
```

## Connect a Lab

Start the reverse proxy before starting applications that depend on it.

Add the following network to the lab's `compose.yml`:

```yaml
networks:
  proxy:
    external: true
    name: reverse-proxy
```

Connect the application to this network and configure its Traefik labels:

```yaml
services:
  app:
    networks:
      - proxy
    labels:
      - traefik.enable=true
      - traefik.http.routers.app.rule=Host(`app.local`)
      - traefik.http.routers.app.entrypoints=web
      - traefik.http.services.app.loadbalancer.server.port=3000

networks:
  proxy:
    external: true
    name: reverse-proxy
```

Replace `app.local` and `3000` with the application's hostname and internal port.

Add the hostname to `/etc/hosts`:

```text
127.0.0.1 app.local
```

Access the application at `http://app.local`.

## MCP Server (optional)

The `mcp/` directory contains an optional local Model Context Protocol server that lets AI assistants inspect, bootstrap, and troubleshoot this proxy through structured tools. Normal Compose usage is unchanged. See [mcp/README.md](mcp/README.md) for the human guide, safety notes, and tool overview.

## Notes

- Only containers explicitly enabled through `traefik.enable=true` are exposed.
- Keep databases and other internal services off the proxy network unless they need HTTP routing.
- The proxy exposes HTTP on `web` and HTTPS on `websecure`; HTTPS routers use the `lab.test` certificate loaded from `state/dynamic`.
- The Docker socket is mounted read-only, which does not eliminate the security risks of Docker API access.
- The `reverse-proxy` network is managed by this Compose project. Stopping the proxy with `docker compose down` may remove the network when no other containers are using it.
