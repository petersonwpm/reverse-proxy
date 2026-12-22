"""End-to-end route diagnostics."""

from __future__ import annotations

import http.client
import socket
import ssl
import time

from . import certificates
from .config import ProxyPaths, get_paths
from .docker_client import running_traefik_containers
from .hosts import lookup_hostname
from .routes import build_routes, routes_for_host
from .validation import issue, normalize_hostname, normalize_path


def _request(hostname: str, scheme: str, path: str, timeout: float = 4.0) -> dict:
    started = time.monotonic()
    connection: http.client.HTTPConnection
    result: dict = {
        "attempted": True,
        "responded": False,
        "status": None,
        "reason": None,
        "location": None,
        "server": None,
        "content_type": None,
        "elapsed_ms": None,
        "error_type": None,
        "error": None,
        "tls_verified": None,
    }
    try:
        if scheme == "https":
            context = ssl.create_default_context()
            connection = http.client.HTTPSConnection(
                hostname,
                443,
                timeout=timeout,
                context=context,
            )
            result["tls_verified"] = True
        else:
            connection = http.client.HTTPConnection(hostname, 80, timeout=timeout)
        try:
            connection.request(
                "GET",
                path,
                headers={
                    "User-Agent": "reverse-proxy-mcp/0.1",
                    "Accept": "*/*",
                },
            )
            response = connection.getresponse()
            result["responded"] = True
            result["status"] = response.status
            result["reason"] = response.reason
            result["location"] = response.getheader("Location")
            result["server"] = response.getheader("Server")
            result["content_type"] = response.getheader("Content-Type")
            response.read(512)
        finally:
            connection.close()
    except ssl.SSLCertVerificationError as exc:
        result["tls_verified"] = False
        result["error_type"] = "tls_verification_failed"
        result["error"] = getattr(exc, "verify_message", None) or str(exc)
    except ssl.SSLError as exc:
        result["tls_verified"] = False
        result["error_type"] = "tls_error"
        result["error"] = str(exc)
    except ConnectionRefusedError as exc:
        result["error_type"] = "connection_refused"
        result["error"] = str(exc) or "connection refused"
    except socket.gaierror as exc:
        result["error_type"] = "dns_error"
        result["error"] = str(exc)
    except TimeoutError as exc:
        result["error_type"] = "timeout"
        result["error"] = str(exc) or f"no response within {timeout:g}s"
    except OSError as exc:
        result["error_type"] = "connection_error"
        result["error"] = str(exc)
    except http.client.HTTPException as exc:
        result["error_type"] = "http_error"
        result["error"] = str(exc)
    result["elapsed_ms"] = int((time.monotonic() - started) * 1000)
    return result


def _relevant_route_issues(route_data: dict, matching_routes: list[dict]) -> list[dict]:
    if not matching_routes:
        return []
    containers = {route["container"] for route in matching_routes}
    routers = {route["router"] for route in matching_routes}
    relevant: list[dict] = []
    for item in route_data.get("issues", []):
        details = item.get("details") or {}
        if details.get("container") in containers or details.get("router") in routers:
            relevant.append(item)
    return relevant


def check_route(
    hostname_input: str,
    path_input: str = "/",
    *,
    paths: ProxyPaths | None = None,
) -> dict:
    paths = paths or get_paths()
    hostname, host_error = normalize_hostname(hostname_input)
    if host_error or hostname is None:
        return {
            "ok": False,
            "hostname": hostname_input,
            "issues": [
                issue(
                    "invalid_hostname",
                    host_error or "invalid hostname",
                    next_step="Use a hostname such as app.lab.test.",
                )
            ],
        }
    path, path_error = normalize_path(path_input)
    if path_error or path is None:
        return {
            "ok": False,
            "hostname": hostname,
            "issues": [
                issue(
                    "invalid_path",
                    path_error or "invalid path",
                    next_step="Use a path starting with '/' such as /.",
                )
            ],
        }

    issues: list[dict] = []
    host = lookup_hostname(hostname)
    if host["status"] == "unresolved":
        issues.append(
            issue(
                "hostname_not_resolved",
                f"{hostname} does not resolve to 127.0.0.1.",
                next_step=f"Call ensure_host_mapping with hostname '{hostname}' and inspect/apply its result.",
            )
        )
    elif host["status"] == "wrong_address":
        issues.append(
            issue(
                "hostname_resolves_elsewhere",
                f"{hostname} resolves to non-loopback address(es): "
                f"{', '.join(host['resolved_ips'])}.",
                next_step="Use a hostname mapped to 127.0.0.1; requests are not sent to non-loopback addresses.",
            )
        )
    elif host["status"] == "ipv6_only":
        issues.append(
            issue(
                "hostname_resolves_only_to_ipv6_loopback",
                f"{hostname} resolves only to ::1; HTTPS port 443 is bound to 127.0.0.1.",
                next_step="Map the hostname to 127.0.0.1 instead of ::1.",
            )
        )
    elif host["has_ipv6_loopback"]:
        issues.append(
            issue(
                "ipv6_loopback_present",
                f"{hostname} also resolves to ::1; HTTPS port 443 is bound to 127.0.0.1 only.",
                severity="warning",
            )
        )

    cert = certificates.inspect_certificate(paths)
    covered_by = certificates.matching_san(hostname, cert["san_dns"])
    certificate_covered = covered_by is not None
    ca = certificates.ca_status()
    certificate_trusted = bool(ca.get("ca_trusted"))
    under_lab_test = hostname == "lab.test" or hostname.endswith(".lab.test")

    if not cert["valid"]:
        issues.append(
            issue(
                "certificate_not_ready",
                f"Local TLS certificate is not ready: {cert['error'] or 'invalid certificate'}.",
                next_step="Run setup_proxy_env for missing state or renew_certificate for an expired/invalid shared certificate.",
            )
        )
    else:
        if not certificate_covered:
            issues.append(
                issue(
                    "certificate_hostname_not_covered",
                    f"The local certificate does not cover {hostname} "
                    f"(SANs: {', '.join(cert['san_dns']) or 'none'}).",
                    severity="error" if under_lab_test else "warning",
                    next_step=(
                        "Use a hostname under *.lab.test, or renew the shared certificate with the needed SAN."
                    ),
                )
            )
        if not ca.get("mkcert_available"):
            issues.append(
                issue(
                    "mkcert_missing",
                    ca.get("error") or "mkcert is unavailable.",
                    next_step="Install mkcert so the local CA can be inspected or renewed.",
                )
            )
        elif not ca.get("ca_exists"):
            issues.append(
                issue(
                    "mkcert_ca_missing",
                    ca.get("error") or "The mkcert local CA is missing.",
                    next_step="Run mkcert -install in a terminal with user approval, then recheck.",
                )
            )
        elif not certificate_trusted:
            issues.append(
                issue(
                    "mkcert_ca_untrusted",
                    "The mkcert local CA is not present in the system trust store.",
                    next_step="Run mkcert -install in a terminal with user approval, then recheck.",
                )
            )

    containers, route_error = running_traefik_containers()
    route_data: dict = {"routes": [], "containers": [], "issues": []}
    matching_routes: list[dict] = []
    if route_error:
        issues.append(
            issue(
                "route_inspection_failed",
                f"Cannot inspect running Traefik labels: {route_error}",
            )
        )
    else:
        route_data = build_routes(containers)
        matching_routes = routes_for_host(route_data["routes"], hostname)
        if not matching_routes:
            issues.append(
                issue(
                    "route_not_configured",
                    f"No running container defines a Host router for {hostname}.",
                    next_step=(
                        "Enable traefik.enable=true, attach the service to the reverse-proxy network, "
                        "and add a Host(`...`) router rule with a unique name."
                    ),
                )
            )
        issues.extend(_relevant_route_issues(route_data, matching_routes))

    http_result = {
        "attempted": False,
        "responded": False,
        "error_type": None,
        "error": "skipped",
    }
    https_result = dict(http_result)
    if host["has_ipv4_loopback"] or host["has_ipv6_loopback"]:
        http_result = _request(hostname, "http", path)
        https_result = _request(hostname, "https", path)
    else:
        reason = "hostname not resolved to a loopback address"
        http_result["error"] = reason
        https_result["error"] = reason

    for scheme, result in (("http", http_result), ("https", https_result)):
        if not result.get("attempted"):
            continue
        if result["responded"]:
            status = result["status"]
            if status is not None and status >= 500:
                issues.append(
                    issue(
                        f"{scheme}_server_error",
                        f"GET {scheme}://{hostname}{path} returned HTTP {status}.",
                        next_step="Inspect the application container logs and its configured internal port.",
                    )
                )
            elif status == 404:
                issues.append(
                    issue(
                        f"{scheme}_not_found",
                        f"GET {scheme}://{hostname}{path} returned HTTP 404.",
                        severity="warning",
                        next_step="Verify the application serves this path and the router matches the intended container.",
                    )
                )
        elif result.get("error_type") == "tls_verification_failed":
            issues.append(
                issue(
                    f"{scheme}_tls_verification_failed",
                    f"GET {scheme}://{hostname}{path} failed TLS verification: {result.get('error')}",
                    next_step="Ensure the hostname is covered by the certificate and the mkcert CA is trusted (mkcert -install).",
                )
            )
        else:
            issues.append(
                issue(
                    f"{scheme}_unreachable",
                    f"GET {scheme}://{hostname}{path} failed: "
                    f"{result.get('error_type')}: {result.get('error')}",
                    next_step="Check proxy container logs, published ports, host resolution, and the target app container state.",
                )
            )

    next_steps: list[str] = []
    for item in issues:
        step = item.get("next_step")
        if step and step not in next_steps:
            next_steps.append(step)

    summary = {
        "route_configured": bool(matching_routes),
        "host_resolves_to_loopback": host["status"] == "ok",
        "certificate_covered": certificate_covered,
        "certificate_trusted": certificate_trusted,
        "http_responded": bool(http_result.get("responded")),
        "https_responded": bool(https_result.get("responded")),
    }
    summary["ready"] = not any(item["severity"] == "error" for item in issues)
    return {
        "ok": True,
        "hostname": hostname,
        "path": path,
        "summary": summary,
        "checks": {
            "host": host,
            "certificate": {
                "valid": cert["valid"],
                "error": cert["error"],
                "not_after": cert["not_after"],
                "days_remaining": cert["days_remaining"],
                "san_dns": cert["san_dns"],
                "covered_by": covered_by,
            },
            "route": {
                "configured": bool(matching_routes),
                "inspection_error": route_error,
                "matching_routers": matching_routes,
                "total_running_routes": len(route_data["routes"]),
            },
            "http": http_result,
            "https": https_result,
        },
        "issues": issues,
        "next_steps": next_steps,
    }
