# Application Integration

Configure the target application's own `compose.yml`; do not edit the proxy project to add app routes.

## Discover the target

Before editing, identify:

- The Compose project and the service that serves HTTP.
- The port the process listens on **inside the container** (not a host-published port).
- Existing networks, published ports, Compose service name, and any existing Traefik labels.
- The desired hostname. Prefer `<app>.lab.test`, which is covered by the shared wildcard certificate.
- Whether the service needs to talk to internal services (databases, caches); keep those on private networks only.

Choose a short lowercase identifier for Traefik object names, such as `billing`, and prefix every router, service, and middleware name with it. Traefik merges labels from all containers into one global configuration, so generic names like `app` or `web` can collide with other labs.

## Preferred HTTPS template

Example for an app named `billing` with internal port `8000`. Replace all placeholders consistently.

```yaml
services:
  app:
    networks:
      - default
      - proxy
    labels:
      - traefik.enable=true
      - traefik.docker.network=reverse-proxy

      # HTTP router redirects to HTTPS
      - traefik.http.routers.billing.rule=Host(`billing.lab.test`)
      - traefik.http.routers.billing.entrypoints=web
      - traefik.http.routers.billing.middlewares=billing-https-redirect
      - traefik.http.middlewares.billing-https-redirect.redirectscheme.scheme=https

      # HTTPS router
      - traefik.http.routers.billing-secure.rule=Host(`billing.lab.test`)
      - traefik.http.routers.billing-secure.entrypoints=websecure
      - traefik.http.routers.billing-secure.tls=true
      - traefik.http.routers.billing-secure.service=billing

      # Target container port
      - traefik.http.services.billing.loadbalancer.server.port=8000

networks:
  proxy:
    external: true
    name: reverse-proxy
```

Notes:

- `traefik.enable=true` is required because the proxy uses `exposedByDefault=false`.
- `traefik.docker.network=reverse-proxy` is required when the routed container is attached to multiple networks so Traefik chooses the shared network IP. It is harmless with one network and recommended in templates.
- The router `service=` label must match the Traefik service name (`billing`) when it differs from the router name (`billing-secure`).
- `loadbalancer.server.port` is the application's listening port **inside the container**. The app must listen on `0.0.0.0` (not `127.0.0.1`) inside the container.
- Only attach the HTTP service to `proxy`. Do not add the proxy network to databases, Redis, queues, workers, or other private services.
- If the service already has a `default` network, keep it and add `proxy`; if the Compose file defines networks explicitly, include both definitions and mark only `proxy` external.
- Do not publish the application port to the host unless the user needs direct host access. If required, bind it to `127.0.0.1` only to avoid conflicts and exposure.

## HTTP-only template

Use only when HTTPS is not needed or the hostname is covered by another mechanism. Prefer `.lab.test` for consistency, but note the shared certificate only covers `*.lab.test`.

```yaml
services:
  app:
    networks:
      - proxy
    labels:
      - traefik.enable=true
      - traefik.docker.network=reverse-proxy
      - traefik.http.routers.billing-http.rule=Host(`billing.lab.test`)
      - traefik.http.routers.billing-http.entrypoints=web
      - traefik.http.services.billing-http.loadbalancer.server.port=8000

networks:
  proxy:
    external: true
    name: reverse-proxy
```

A hostname outside `.lab.test` (such as `billing.local`) is not covered by the shared certificate; do not claim HTTPS works for it.

## Application-level settings

Traefik terminates TLS and forwards requests to the container. Update the app as needed so generated URLs, redirects, cookies, and host validation match the external hostname:

- Bind the server to `0.0.0.0:<port>` inside the container.
- Configure framework-specific trusted proxy/forwarded-header handling if the app generates absolute URLs or uses secure cookies behind HTTPS (for example `X-Forwarded-Proto: https`).
- Include the external hostname in allowed hosts/CSRF trusted origins/base URLs (for example `https://billing.lab.test`).
- Ensure the container's healthcheck, if any, uses an address the container can reach.
- Do not put databases or admin/internal services on the proxy network.

## Apply and verify

1. Validate Compose syntax in the application directory:

   ```bash
   docker compose config --quiet
   ```

2. Ensure hostname resolution (see `environment-setup.md`), then start or recreate the application:

   ```bash
   docker compose up -d
   ```

   Traefik discovers label changes automatically through the Docker provider; do not restart the shared proxy.

3. Check routes and end-to-end access:

   - Preferred: call `list_routes` to verify the router appears without duplicate/collision issues and is attached to `reverse-proxy`, then call `check_route` for the hostname and a path that should return a valid response (often `/`, or `/health` if the app has no root page).
   - Manual fallback:

     ```bash
     docker ps --filter label=traefik.enable=true
     curl -I http://billing.lab.test/
     curl -fsS https://billing.lab.test/
     ```

   The HTTP router normally returns `301`/`308` to HTTPS; the HTTPS request must validate without `-k`.

4. If the app returns an error through the proxy, use `references/troubleshooting.md` and check the application logs before changing Traefik settings.
