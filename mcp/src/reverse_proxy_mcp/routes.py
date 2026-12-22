"""Extract Traefik router configuration from Docker labels."""

from __future__ import annotations

import re
from collections import defaultdict

from .config import PROXY_NETWORK
from .validation import issue

_ROUTER_PREFIX = "traefik.http.routers."
_SERVICE_PREFIX = "traefik.http.services."
_MIDDLEWARE_PREFIX = "traefik.http.middlewares."
_HOST_LITERAL = re.compile(r"[`\"]([^`\"]+)[`\"]")


def _extract_sections(labels: dict[str, str], prefix: str) -> dict[str, dict[str, str]]:
    sections: dict[str, dict[str, str]] = {}
    for key, value in labels.items():
        if not key.startswith(prefix):
            continue
        remainder = key[len(prefix) :]
        if "." not in remainder:
            continue
        name, attribute = remainder.split(".", 1)
        sections.setdefault(name, {})[attribute] = value
    return sections


def extract_hosts(rule: str) -> list[str]:
    """Extract literal hostnames from Host(...) matchers in a Traefik rule."""
    hosts: list[str] = []
    for matcher in re.finditer(r"(?<![A-Za-z])Host\s*\(([^)]*)\)", rule or ""):
        for literal in _HOST_LITERAL.findall(matcher.group(1)):
            host = literal.strip().lower().rstrip(".")
            if host and host not in hosts:
                hosts.append(host)
    return hosts


def build_routes(containers: list[dict]) -> dict:
    routes: list[dict] = []
    container_summaries: list[dict] = []
    router_owners: dict[str, list[str]] = defaultdict(list)
    service_owners: dict[str, list[str]] = defaultdict(list)
    issues: list[dict] = []

    for raw in containers:
        config = raw.get("Config") or {}
        labels = {
            str(key): str(value)
            for key, value in (config.get("Labels") or {}).items()
            if value is not None
        }
        if labels.get("traefik.enable", "").strip().lower() != "true":
            continue

        name = (raw.get("Name") or "").strip("/")
        networks = sorted(((raw.get("NetworkSettings") or {}).get("Networks") or {}).keys())
        proxy_attached = PROXY_NETWORK in networks
        selected_network = labels.get("traefik.docker.network")
        project = labels.get("com.docker.compose.project")
        compose_service = labels.get("com.docker.compose.service")

        routers = _extract_sections(labels, _ROUTER_PREFIX)
        services = _extract_sections(labels, _SERVICE_PREFIX)
        middlewares = _extract_sections(labels, _MIDDLEWARE_PREFIX)

        if not proxy_attached:
            issues.append(
                issue(
                    "container_not_on_proxy_network",
                    f"Container {name} has traefik.enable=true but is not attached to the "
                    f"'{PROXY_NETWORK}' network.",
                    next_step=f"Attach the routed service to the external '{PROXY_NETWORK}' network.",
                    details={"container": name, "networks": networks},
                )
            )
        if proxy_attached and len(networks) > 1:
            if not selected_network:
                issues.append(
                    issue(
                        "network_selection_missing",
                        f"Container {name} is on multiple networks and does not set "
                        "traefik.docker.network.",
                        severity="warning",
                        next_step=f"Add label traefik.docker.network={PROXY_NETWORK}.",
                        details={"container": name, "networks": networks},
                    )
                )
            elif selected_network != PROXY_NETWORK:
                issues.append(
                    issue(
                        "network_selection_mismatch",
                        f"Container {name} sets traefik.docker.network={selected_network}, "
                        f"not '{PROXY_NETWORK}'.",
                        next_step=f"Use traefik.docker.network={PROXY_NETWORK} so Traefik selects the shared network.",
                        details={"container": name, "networks": networks},
                    )
                )

        for service_name in services:
            service_owners[service_name].append(name)

        for router_name, attributes in routers.items():
            router_owners[router_name].append(name)
            rule = attributes.get("rule", "")
            service_name = attributes.get("service") or router_name
            entrypoints = [
                item.strip()
                for item in attributes.get("entrypoints", "").split(",")
                if item.strip()
            ]
            middlewares_for_router = [
                item.strip()
                for item in attributes.get("middlewares", "").split(",")
                if item.strip()
            ]
            service_attributes = services.get(service_name) or {}
            port = service_attributes.get("loadbalancer.server.port")
            if port is None and services:
                # Traefik can infer a single service if no explicit service label exists.
                port = next(iter(services.values())).get("loadbalancer.server.port")
            tls_enabled = attributes.get("tls", "").strip().lower() == "true" or any(
                key.startswith("tls.") for key in attributes
            )
            routes.append(
                {
                    "router": router_name,
                    "container": name,
                    "project": project,
                    "compose_service": compose_service,
                    "rule": rule,
                    "hosts": extract_hosts(rule),
                    "entrypoints": entrypoints,
                    "middlewares": middlewares_for_router,
                    "tls": tls_enabled,
                    "service": service_name,
                    "service_defined": service_name in services,
                    "port": port,
                    "networks": networks,
                    "proxy_attached": proxy_attached,
                    "selected_network": selected_network,
                }
            )
            if not rule:
                issues.append(
                    issue(
                        "router_rule_missing",
                        f"Router {router_name} on {name} has no rule label.",
                        next_step=f"Set traefik.http.routers.{router_name}.rule=Host(`app.lab.test`).",
                    )
                )
            if not entrypoints:
                issues.append(
                    issue(
                        "router_entrypoints_missing",
                        f"Router {router_name} on {name} does not set entrypoints.",
                        severity="warning",
                        next_step="Set entrypoints=web or websecure as appropriate.",
                    )
                )

        container_summaries.append(
            {
                "container": name,
                "project": project,
                "compose_service": compose_service,
                "networks": networks,
                "proxy_attached": proxy_attached,
                "selected_network": selected_network,
                "routers": sorted(routers),
                "services": sorted(services),
                "middlewares": sorted(middlewares),
            }
        )

    for router_name, owners in router_owners.items():
        if len(owners) > 1:
            issues.append(
                issue(
                    "duplicate_router_name",
                    f"Router name '{router_name}' is defined on multiple containers: "
                    f"{', '.join(sorted(set(owners)))}.",
                    next_step="Use a unique router name per application to avoid Traefik label collisions.",
                    details={"router": router_name, "containers": sorted(set(owners))},
                )
            )
    for service_name, owners in service_owners.items():
        if len(owners) > 1:
            issues.append(
                issue(
                    "duplicate_service_name",
                    f"Traefik service name '{service_name}' is defined on multiple containers: "
                    f"{', '.join(sorted(set(owners)))}.",
                    severity="warning",
                    next_step="Use a unique service name per application.",
                    details={"service": service_name, "containers": sorted(set(owners))},
                )
            )

    return {
        "routes": routes,
        "containers": container_summaries,
        "issues": issues,
    }


def routes_for_host(routes: list[dict], hostname: str) -> list[dict]:
    host = hostname.lower().rstrip(".")
    return [route for route in routes if host in route["hosts"]]
