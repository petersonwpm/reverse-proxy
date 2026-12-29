# Environment Setup

The shared proxy is provided by the
[reverse-proxy project](https://github.com/petersonwpm/reverse-proxy) and runs
Traefik `v3.6` with Docker Compose. Commands below use
`<reverse-proxy-dir>` for the local checkout path; use the checkout configured
for this machine (or `$REVERSE_PROXY_ROOT` when set).

## Requirements

- Docker Engine and Docker Compose v2, usable by the current user (`docker info` works without sudo)
- `mkcert` for local certificate generation/renewal
- User authorization for privileged steps: trusting the CA (`mkcert -install`) and editing `/etc/hosts`

Verify before changing anything:

```bash
docker info --format '{{.ServerVersion}}'
docker compose version
mkcert -CAROOT
```

If Docker or Compose is missing, report the blocker; do not install packages without user approval. If `docker info` fails with permission denied, fix Docker access rather than switching to `sudo docker`.

## Preferred path: MCP tools

1. Call `proxy_status`.
   - `ready: true` means prerequisites, certificate/key, CA trust, dynamic config, container, network, and port publication look healthy.
   - Read every item in `issues`; warnings such as `certificate_missing_apex` do not block subdomain routing.
2. If not ready and Docker/mkcert prerequisites exist, call `setup_proxy_env`.
   - It creates missing `state/` directories, a missing `lab.test` + `*.lab.test` certificate, and missing `state/dynamic/lab.test.yml`.
   - It runs `docker compose up -d` in the reverse-proxy checkout.
   - It returns `actions`, `ready`, `issues`, and the updated `status`. Surface any remaining user action rather than claiming setup is complete.
3. For an untrusted CA, ask the user to run `mkcert -install` in a terminal, then call `proxy_status` again.
4. Use `ensure_host_mapping` for each hostname; see below.

## Manual fallback

Start or reconcile the proxy:

```bash
cd <reverse-proxy-dir>
docker compose config --quiet
docker compose up -d
docker compose ps
docker compose logs --tail=100 traefik
```

Check container and network state:

```bash
docker inspect reverse-proxy
docker network inspect reverse-proxy
```

Expected:

- Container `reverse-proxy` is running and attached to network `reverse-proxy`.
- Ports `80/tcp` and `443/tcp` are published; `443` is bound to `127.0.0.1`.
- Network `reverse-proxy` is a Docker bridge created by this Compose project.

`docker compose up -d` is safe to repeat. Do not use `down` or `down -v`.

### Bootstrap missing state files

A fresh checkout has no `state/` contents. `state/` is ignored by Git (`state/` in `.gitignore` and locally in `.git/info/exclude`), so never assume committed files exist and never commit generated private keys.

Create the directories and initial certificate only if the certificate/key pair is missing:

```bash
cd <reverse-proxy-dir>
mkdir -p state/certs state/dynamic
mkcert -cert-file state/certs/lab.test.pem \
  -key-file state/certs/lab.test-key.pem \
  lab.test '*.lab.test'
chmod 600 state/certs/lab.test-key.pem
```

Create the dynamic TLS configuration only if `state/dynamic/lab.test.yml` is missing:

```yaml
tls:
  certificates:
    - certFile: /state/certs/lab.test.pem
      keyFile: /state/certs/lab.test-key.pem
```

The paths inside that YAML are container paths (`/state` is bind-mounted read-only from `./state`), not host paths.

Rules:

- Do not overwrite probe certificates or partial cert/key state. Inspect first. If only one of cert/key exists, stop and ask before replacing files.
- Do not regenerate an existing valid shared certificate just to add a hostname; use a hostname under `*.lab.test`. Only `renew_certificate` with explicit confirmation (or a user-approved equivalent) should replace the shared certificate.
- The current live certificate may only include `*.lab.test` while a fresh bootstrap includes both `lab.test` and `*.lab.test`. Avoid apex `lab.test` routes unless the certificate includes it.
- Traefik watches `state/dynamic` (`providers.file.watch=true`), so changing the dynamic config/certificate is picked up without a proxy restart.

### Trust the CA

For HTTPS without browser warnings or `curl -k`, the mkcert CA must be trusted on the host. On this host it is normally already installed. Check with `proxy_status` (`ca.ca_trusted`) or a verified HTTPS request. If untrusted, ask the user to run:

```bash
mkcert -install
```

This modifies the system/browser trust store and may require elevation. Do not attempt unattended password prompts from an MCP tool.

## Hostname resolution

The proxy does not provide DNS. Each exact hostname used by an app must resolve to `127.0.0.1`.

Preferred:

1. Call `ensure_host_mapping("app.lab.test")` (dry run).
2. If `complete` is false and `requires_apply` is true, call `ensure_host_mapping("app.lab.test", apply=true)`.
3. If it returns `requires_elevation`, run the returned `required_command` in a terminal with user approval, or ask the user to add the line:

```text
127.0.0.1 app.lab.test
```

Rules:

- `/etc/hosts` has no wildcard syntax; add each hostname.
- Use IPv4 `127.0.0.1`. Port 443 is bound to IPv4 loopback only, while `localhost`/`::1` can resolve to IPv6 and fail HTTPS.
- Never overwrite or remove unrelated or conflicting entries. If a hostname already maps to another IP, stop and resolve it with the user.
- If DNS/adguard already resolves the hostname to `127.0.0.1`, no hosts edit is needed.
- Avoid duplicate lines; the MCP tool is idempotent.

Verify resolution carefully (DNS lookups for nonexistent names can stall):

```bash
getent hosts app.lab.test
```

## Smoke test (optional)

`test-compose.yml` defines a temporary `traefik/whoami` container at `teste.local` using only HTTP.

```bash
# Add a hosts mapping for teste.local first (apply via ensure_host_mapping or user-approved edit)
cd <reverse-proxy-dir>
docker compose -f test-compose.yml up -d
curl -fsS http://teste.local/
docker compose -f test-compose.yml down
```

This cleanup removes only the test container. It does not tear down the main proxy or its external network. `teste.local` is not covered by the `*.lab.test` certificate; do not use it to validate HTTPS.

## Shared-network cautions

- The external network `reverse-proxy` is managed by the proxy Compose project. Start the proxy before apps that declare it external.
- Stopping the proxy with `docker compose down` can remove the network when no other containers are attached. Never do that as routine cleanup.
- An MCP setup call is idempotent and additive; it never removes containers, networks, certificates, or state.
