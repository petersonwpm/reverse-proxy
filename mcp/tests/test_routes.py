from __future__ import annotations

from reverse_proxy_mcp.routes import build_routes, extract_hosts, routes_for_host


def container(name: str, labels: dict[str, str], networks: list[str] | None = None) -> dict:
    return {
        "Name": f"/{name}",
        "Config": {"Labels": labels},
        "NetworkSettings": {
            "Networks": {
                network: {}
                for network in (["reverse-proxy"] if networks is None else networks)
            }
        },
    }


def test_extract_hosts_ignores_hostregexp_and_handles_multiple_hosts():
    rule = "Host(`app.lab.test`) && PathPrefix(`/`) || Host(\"other.lab.test\")"
    assert extract_hosts(rule) == ["app.lab.test", "other.lab.test"]
    assert extract_hosts("HostRegexp(`^.+\\.lab\\.test$`)") == []


def test_build_routes_basic_https_configuration():
    labels = {
        "traefik.enable": "true",
        "traefik.docker.network": "reverse-proxy",
        "traefik.http.routers.billing.rule": "Host(`billing.lab.test`)",
        "traefik.http.routers.billing.entrypoints": "web",
        "traefik.http.routers.billing.middlewares": "billing-redirect",
        "traefik.http.routers.billing-secure.rule": "Host(`billing.lab.test`)",
        "traefik.http.routers.billing-secure.entrypoints": "websecure",
        "traefik.http.routers.billing-secure.tls": "true",
        "traefik.http.routers.billing-secure.service": "billing",
        "traefik.http.services.billing.loadbalancer.server.port": "8000",
        "traefik.http.middlewares.billing-redirect.redirectscheme.scheme": "https",
        "com.docker.compose.project": "billing",
    }
    data = build_routes([container("billing-app", labels, ["default", "reverse-proxy"])])

    assert data["issues"] == []
    assert len(data["routes"]) == 2
    matching = routes_for_host(data["routes"], "billing.lab.test")
    assert len(matching) == 2
    assert any(route["tls"] is True for route in matching)
    assert all(route["port"] == "8000" for route in matching)
    assert all(route["proxy_attached"] is True for route in matching)


def test_build_routes_detects_duplicate_router_and_missing_network():
    labels = {
        "traefik.enable": "true",
        "traefik.http.routers.app.rule": "Host(`app.lab.test`)",
        "traefik.http.routers.app.entrypoints": "web",
    }
    data = build_routes(
        [
            container("app-one", labels, ["reverse-proxy"]),
            container("app-two", labels, []),
        ]
    )
    codes = {item["code"] for item in data["issues"]}
    assert "duplicate_router_name" in codes
    assert "container_not_on_proxy_network" in codes


def test_build_routes_warns_about_multi_network_selection():
    labels = {
        "traefik.enable": "true",
        "traefik.http.routers.app.rule": "Host(`app.lab.test`)",
        "traefik.http.routers.app.entrypoints": "web",
    }
    data = build_routes([container("app", labels, ["default", "reverse-proxy"])])
    assert any(item["code"] == "network_selection_missing" for item in data["issues"])
