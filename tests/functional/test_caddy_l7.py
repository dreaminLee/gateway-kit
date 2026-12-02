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


def _tls_host(host, https_port=8443):
    return host(
        machine=machine_toml(tls="internal", https_port=https_port),
        local=local_toml(lan_ip="192.0.2.10", vpn_ip="192.0.2.11"),
        services={"app": service_toml("app", port=8088)},
    )


def test_tls_global_options_and_ca_endpoint(host):
    config = load(_tls_host(host))
    text = render_caddyfile(config, "# H")

    assert "auto_https disable_redirects" in text
    assert "auto_https off" not in text
    assert "default_sni 192.0.2.10" in text
    assert "handle /ca.crt {" in text


def test_tls_service_sites_use_hostname_and_ip(host):
    config = load(_tls_host(host))
    text = render_service_site(config, config.services[0], "# H")

    assert (
        "https://app.demo-host.local:8443, https://app-demo-host.local:8443 {" in text
    )
    assert (
        "https://192.0.2.10:8088, https://127.0.0.1:8088, "
        "https://localhost:8088, https://192.0.2.11:8088 {"
    ) in text
    assert text.count("tls internal") == 2


def test_tls_serves_nav_page_on_https_port(host):
    config = load(_tls_host(host))
    text = render_caddyfile(config, "# H")

    assert (
        "https://demo-host.local, https://localhost, https://127.0.0.1, "
        "https://192.0.2.10, https://192.0.2.11 {" in text
    )


def test_off_mode_has_no_https_nav_site(host):
    config = load(host(services={"app": service_toml("app", port=8088)}))
    text = render_caddyfile(config, "# H")
    assert "https://" not in text


SESSION_HASH = "pbkdf2_sha256$200000$salt$deadbeef"


def _session_host(host):
    return host(
        machine=machine_toml(tls="internal", https_port=443),
        local=local_toml(
            lan_ip="192.0.2.10",
            session_auth={
                "secret": "0123456789abcdef0123",
                "ttl": 3600,
                "users": {"alice": SESSION_HASH},
            },
        ),
        services={
            "gated": service_toml("gated", port=8088, auth="session"),
            "open": service_toml("open", port=8089),
        },
    )


def test_session_gate_wraps_site_in_route(host):
    config = load(_session_host(host))
    gated = next(s for s in config.services if s.slug == "gated")
    open_service = next(s for s in config.services if s.slug == "open")

    text = render_service_site(config, gated, "# H")
    assert "@auth path /_auth/*" in text
    assert "uri strip_prefix /_auth" in text
    assert "rewrite /check" in text
    assert "header @has_cookie Set-Cookie" in text
    assert "request_header -Remote-User" in text
    assert text.count("@auth path /_auth/*") == 2  # A/B 与 C 各一个门

    assert "_auth" not in render_service_site(config, open_service, "# H")
