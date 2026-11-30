"""Caddyfile 生成（pytest）。"""

from gateway_kit.render.caddy_l7 import render_caddyfile, render_service_site
from tests.helpers import load, local_toml, machine_toml, service_toml


def test_main_site_has_health_nav_and_import(host):
    root = host(
        local=local_toml(lan_ip="192.0.2.10", vpn_ip="192.0.2.11"),
        services={"app": service_toml("app", port=8088)},
    )
    text = render_caddyfile(load(root), "# H")

    assert text.startswith("# H\n")
    assert "auto_https off" in text
    assert "@nav host demo-host.local localhost 127.0.0.1 192.0.2.10 192.0.2.11" in text
    assert "handle /health {" in text
    assert 'respond "ok" 200' in text
    assert 'respond "unknown host" 404' in text
    assert "import conf.d/*.caddyfile" in text


def test_main_site_includes_nav_hosts(host):
    root = host(
        machine=machine_toml(nav={"hosts": ["gateway"]}),
        services={"app": service_toml("app", port=8088)},
    )
    text = render_caddyfile(load(root), "# H")

    assert (
        "@nav host demo-host.local localhost 127.0.0.1 "
        "gateway.demo-host.local gateway-demo-host.local 192.0.2.10"
    ) in text


def test_service_site_has_ab_and_c_addresses(host):
    root = host(
        machine=machine_toml(http_port=8080),
        services={"app": service_toml("app", port=8088)},
    )
    config = load(root)
    text = render_service_site(config, config.services[0], "# H")

    assert text.startswith("# H\n")
    assert "http://app.demo-host.local:8080, http://app-demo-host.local:8080 {" in text
    assert ":8088 {" in text
    assert "reverse_proxy app:3000" in text
    assert text.count("log {") == 2
    assert text.count("output stderr") == 2


def test_rewrite_host_headers(host):
    root = host(
        services={"app": service_toml("app", port=8088, rewrite_host="127.0.0.1:6806")},
    )
    config = load(root)
    text = render_service_site(config, config.services[0], "# H")

    assert "header_up Host 127.0.0.1:6806" in text
    assert 'header_up Origin "http://127.0.0.1:6806"' in text
    assert "header_up Sec-Fetch-Site same-origin" in text
    assert "reverse_proxy app:3000 {" in text


def test_static_and_api_handler(host):
    root = host(
        services={
            "app": service_toml(
                "app",
                port=8088,
                root="web",
                api=["/sessions", "/events"],
                rewrite_host="127.0.0.1:6806",
            )
        },
    )
    config = load(root)
    text = render_service_site(config, config.services[0], "# H")

    assert "@api path /sessions* /events*" in text
    assert "request_body {" in text
    assert "max_size 32MB" in text
    assert "flush_interval -1" in text
    assert "transport http {" in text
    assert "read_timeout 0" in text
    assert "root * /sites/app" in text
    assert "try_files {path} /index.html" in text
    assert "file_server" in text


def test_static_only_handler(host):
    root = host(
        services={"app": service_toml("app", port=8088, root="web")},
    )
    config = load(root)
    text = render_service_site(config, config.services[0], "# H")

    assert "root * /sites/app" in text
    assert "@api" not in text
    assert "reverse_proxy" not in text


def test_main_site_without_lan_or_vpn(host):
    root = host(
        local=local_toml(lan_ip=None, l4_allow=None),
        services={"app": service_toml("app", port=8088)},
    )
    text = render_caddyfile(load(root), "# H")
    assert "@nav host demo-host.local localhost 127.0.0.1\n" in text
