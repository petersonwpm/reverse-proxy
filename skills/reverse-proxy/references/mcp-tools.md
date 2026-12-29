# MCP Tool Reference for Agents

Use this reference for exact inputs, outputs, and decision rules for the `reverse-proxy` MCP server. Read the main `SKILL.md` first for workflow and safety boundaries. If the MCP server is not configured, use the CLI fallbacks in `environment-setup.md` and `app-integration.md`.

Tool names may be namespaced by the client (for example under a `reverse-proxy` server); the underlying names below are the contract.

## Common conventions

- Every tool returns a JSON object. Check the operation's own fields rather than assuming HTTP/tool success means the desired state was reached.
- `ok: false` means input validation failed, an operation failed, or a conflict/precondition blocked the request. `issues` explains why.
- `issues` items have `code`, `severity` (`error` or `warning`), `message`, and usually `next_step` and optional `details`.
- For readiness-style tools (`proxy_status`, `setup_proxy_env`, `check_route`), `ready` is true only when there are no `error` issues. Warnings do not block readiness but should be reported if relevant.
- Do not hide errors or warnings from tool output when reporting to the user. Include relevant `next_step` instructions.
- Never bypass safety outcomes such as `host_mapping_conflict`, `partial_certificate_state`, `confirmation_required`, or `requires_elevation`.

## `proxy_status`

**Input:** none.

**Output fields:** `ok`, `ready`, `root`, `checks`, `certificate`, `ca`, `dynamic_config`, `container`, `network`, `issues`.

- `checks`: Docker/Compose/daemon availability, versions, Compose config validation.
- `certificate`: paths, existence, validity, error, subject/issuer, dates, days remaining, SAN DNS names, `key_matches`, `covers_wildcard`, `covers_apex`.
- `ca`: mkcert availability, CA root path, existence, `ca_trusted`, trust location/error.
- `dynamic_config`: path, existence, whether it references the expected cert/key paths.
- `container`: name/image/status/running/health/networks/ports/mounts, or `null`.
- `network`: `reverse-proxy` network details, or `null`.
- Read-only; safe to call repeatedly.

Use it before integrating an app, after failures, and as a post-setup verification.

## `setup_proxy_env`

**Input:** none.

**Output fields:** `ok`, `ready`, `actions`, `issues`, `status` (nested `proxy_status` snapshot).

Behavior:

- Validates Docker/Compose/daemon before side effects; returns error issues if unavailable.
- Creates missing `state/certs` and `state/dynamic` directories.
- Generates an initial certificate only when both cert and key are missing. If only one exists, returns `partial_certificate_state` and makes no replacement.
- Writes `state/dynamic/lab.test.yml` only when missing; existing custom config is preserved (and a warning may note it does not reference the expected cert paths).
- Runs `docker compose up -d` in the reverse-proxy repo and waits briefly for the container to run.
- Never installs CA trust, edits `/etc/hosts`, removes containers/networks, or overwrites an existing certificate.

Action on result:

1. Read `actions` and report them.
2. If `ready` is false, follow `issues[].next_step` (for example ask the user to run `mkcert -install` or apply a hosts mapping).
3. Call `proxy_status` only if you need a fresh snapshot after user action.

## `renew_certificate`

**Input:** `confirm` (boolean, default `false`).

- `confirm=false` or omitted: returns `ok: false` with issue `confirmation_required` and makes no changes. Never call with `confirm=true` unless the user explicitly approved replacing the shared certificate or the task clearly requires certificate renewal.
- `confirm=true`: backs up existing cert/key under `state/backups/certs-<timestamp>/`, generates a new `lab.test` + `*.lab.test` cert via mkcert, atomically replaces the files, verifies the new cert, and returns:

**Output fields:** `ok`, `ready`, `actions`, `backup_dir`, `certificate`, `issues`.

`ok` reflects certificate generation/replacement; `ready` reflects overall proxy status afterward. Report the backup location. Traefik watches `state/dynamic`; no proxy restart is needed, but verify with `check_route` afterward.

## `list_routes`

**Input:** none.

**Output fields:** `ok`, `count`, `routes`, `containers`, `issues`.

Each route includes: `router`, `container`, `project`, `compose_service`, `rule`, `hosts`, `entrypoints`, `middlewares`, `tls`, `service`, `service_defined`, `port`, `networks`, `proxy_attached`, `selected_network`.

Each container summary includes: `container`, `project`, `compose_service`, `networks`, `proxy_attached`, `selected_network`, `routers`, `services`, `middlewares`.

Relevant issue codes include `container_not_on_proxy_network`, `network_selection_missing`, `network_selection_mismatch`, `duplicate_router_name`, `duplicate_service_name`, `router_rule_missing`, `router_entrypoints_missing`.

The list includes all enabled running containers on the host, not only the app being integrated. Focus on routes whose `hosts` match the target hostname and on issues affecting that container/router, but do not hide collisions that can affect the target.

## `check_route`

**Inputs:**

- `hostname` (required): a DNS hostname such as `app.lab.test`.
- `path` (optional, default `/`): an HTTP path starting with `/`.

**Invalid input:** returns `ok: false` with `invalid_hostname` or `invalid_path`; no network requests.

**Valid input output fields:** `ok`, `hostname`, `path`, `summary`, `checks`, `issues`, `next_steps`.

- `summary`: `route_configured`, `host_resolves_to_loopback`, `certificate_covered`, `certificate_trusted`, `http_responded`, `https_responded`, `ready`.
- `checks.host`: hosts-file IPs, resolved IPs, resolver error/status (`ok`, `unresolved`, `wrong_address`, `ipv6_only`), IPv4/IPv6 loopback flags.
- `checks.certificate`: validity, error, expiry/days remaining, SANs, `covered_by`.
- `checks.route`: `configured`, `inspection_error`, `matching_routers`, total running routes.
- `checks.http` and `checks.https`: `attempted`, `responded`, `status`, `reason`, `location`, `server`, `content_type`, `elapsed_ms`, `error_type`, `error`, `tls_verified`.

Behavior and interpretation:

- Requests are only sent when the host resolves to a loopback address; otherwise they are skipped with an error.
- DNS resolution is bounded (~2 seconds); HTTP/HTTPS requests use ~4 second timeouts.
- Response status >= 500 is an error; 404 is a warning; 2xx/3xx/other responses are recorded without being treated as server errors.
- TLS verification failures produce `http(s)_tls_verification_failed` or related issues. Do not use `curl -k` to fake success.
- A hostname outside `.lab.test` is not required to be covered by the local wildcard certificate; missing coverage is a warning in that case, but HTTPS will still likely fail certificate validation.
- `ready: false` means at least one error issue exists. Use `next_steps` and `issues[].code` to decide whether the fix belongs in the app Compose labels, host mapping, certificate/CA, or container state.

## `ensure_host_mapping`

**Inputs:**

- `hostname` (required): DNS hostname to map to `127.0.0.1`.
- `apply` (boolean, default `false`): when false, perform a dry run; when true, append the mapping if safe.

**Output fields (common):** `ok`, `hostname`, `hosts_path`, `complete`, `requires_apply`, `applied`, `actions`, `issues`, `resolution`. Successful/dry-run results also include `required_command` (or `null`); elevation failure adds `requires_elevation: true`.

Behavior and safe usage:

- Validates hostname format; rejects IPs, `localhost`, and invalid labels.
- Reads hosts-file entries directly and bounds DNS resolution (~2 seconds).
- If already resolving to IPv4 loopback `127.0.0.1`, returns `complete: true` with no changes.
- If the hostname is already mapped in `/etc/hosts` to a non-loopback address, returns `host_mapping_conflict` and never edits the file.
- If it resolves elsewhere through DNS, returns `hostname_resolves_elsewhere` and never sends traffic or edits the file.
- Dry run on an unresolved hostname returns `ok: true`, `complete: false`, `requires_apply: true`, and `required_command`.
- `apply=true` appends `127.0.0.1 <hostname>`:

  - If the hosts file is directly writable, writes it.
  - Otherwise attempts `sudo -n tee -a <hosts_path>` (noninteractive only; never prompts for a password).
  - If elevation fails, returns `ok: false`, `requires_elevation: true`, and `required_command`; ask the user/run it in a terminal with approval.
  - If appended but resolution is not yet visible, returns a warning `hostname_resolution_not_refreshed` and `complete` may remain false; do not add duplicate lines.

Apply rule for agents: the default dry run is safe. Only call `apply=true` when the task authorizes modifying `/etc/hosts` or the user approves the change; otherwise return the exact command for the user.

## Failure handling

- If a tool returns `internal_error`, inspect server logs and repository state; do not retry blindly or modify state/ arbitrarily.
- If a Mutating tool fails midway, read its `actions` and `issues` before retrying. `setup_proxy_env` is idempotent; `renew_certificate` requires fresh explicit confirmation if retrying.
- If MCP is unavailable or not configured, fall back to CLI diagnostics in `environment-setup.md`, `app-integration.md`, and `troubleshooting.md`.
