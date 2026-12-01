"""导航页与 services.json（pytest）。"""

import json
import re
from datetime import datetime

import pytest

from gateway_kit.errors import GatewayError
from gateway_kit.render.nav import render_nav_files, service_updated_dates
from tests.helpers import load, local_toml, machine_toml, service_toml

UPDATED = {
    "app": "2026-03-02",
    "hidden": "2025-12-18",
    "plain": "2024-11-02",
}


def _files(host, **kwargs):
    root = host(**kwargs)
    return root, render_nav_files(load(root), "<!-- H -->", UPDATED)


def _page_data(page):
    match = re.search(
        r'<script type="application/json" id="services">(.*?)</script>',
        page,
        re.S,
    )
    assert match is not None
    return json.loads(match.group(1))


def _services_file(files):
    return json.loads(files["www/services.json"])


def test_index_has_header_controls_and_probe(host):
    _, files = _files(host, services={"app": service_toml("app", port=8088)})
    page = files["www/index.html"]

    assert page.startswith("<!-- H -->\n<!doctype html>")
    assert "<title>demo-host 服务</title>" in page
    assert 'id="theme-light"' in page
    assert 'id="q"' in page
    assert 'id="sort"' in page
    assert "fetch(" in page
    assert 'mode: "no-cors"' in page
    assert 'cache: "no-store"' in page
    assert "1500" in page
    assert "AbortController" in page
    assert "prefers-color-scheme" in page
    assert "localStorage" in page
    assert "services.json" not in page


def test_page_json_and_cards(host):
    _, files = _files(
        host,
        services={"app": service_toml("app", port=8091, desc="代码托管")},
    )
    page = files["www/index.html"]
    data = _page_data(page)

    assert data["schema"] == 1
    assert data["label"] == "demo-host"
    assert data["http_port"] == 80
    entry = data["services"][0]
    assert entry == {
        "slug": "app",
        "name": "App",
        "desc": "代码托管",
        "icon": "",
        "port": 8091,
        "nav": True,
        "updated": "2026-03-02",
        "a": "http://app.demo-host.local/",
        "b": "http://app-demo-host.local/",
        "c": "http://192.0.2.10:8091/",
    }

    assert 'data-slug="app" data-port="8091"' in page
    assert 'data-a="http://app.demo-host.local/"' in page
    assert 'data-b="http://app-demo-host.local/"' in page
    assert 'data-candidate="a"' in page
    assert 'data-candidate="b"' in page
    assert 'data-candidate="c" href="http://192.0.2.10:8091/" hidden' in page
    assert "未探测" in page
    assert "更新 2026-03-02" in page


def test_services_json_is_machine_readable(host):
    _, files = _files(
        host,
        services={"app": service_toml("app", port=8088, icon="git")},
    )
    data = _services_file(files)

    assert data["schema"] == 1
    assert data["label"] == "demo-host"
    entry = data["services"][0]
    assert set(entry) == {
        "slug",
        "name",
        "desc",
        "icon",
        "port",
        "nav",
        "updated",
        "a",
        "b",
        "c",
    }
    assert entry["icon"] == "git"
    assert "upstream" not in entry
    assert files["www/services.json"].endswith("\n")


def test_nav_false_and_disabled_are_excluded(host):
    _, files = _files(
        host,
        services={
            "app": service_toml("app", port=8088),
            "hidden": service_toml("hidden", port=8089, nav=False),
            "off": service_toml("off", port=8090, enabled=False),
        },
    )
    page = files["www/index.html"]
    data = _services_file(files)

    assert [entry["slug"] for entry in data["services"]] == ["app", "hidden"]
    assert data["services"][1]["nav"] is False
    assert 'data-slug="hidden"' not in page
    assert 'data-slug="off"' not in page


def test_custom_title(host):
    _, files = _files(
        host,
        machine=machine_toml(nav={"title": "我的服务"}),
        services={"app": service_toml("app", port=8088)},
    )
    page = files["www/index.html"]
    assert "<title>我的服务</title>" in page
    assert '<h1 id="title">我的服务</h1>' in page


def test_builtin_and_emoji_icons(host):
    _, files = _files(
        host,
        services={
            "app": service_toml("app", port=8088, icon="git"),
            "rocket": service_toml("rocket", port=8089, icon="🚀"),
            "plain": service_toml("plain", port=8090),
        },
    )
    page = files["www/index.html"]
    assert '<circle cx="6" cy="6" r="2"/>' in page
    assert "🚀" in page
    assert '<rect x="4" y="4" width="16" height="16" rx="3"/>' in page


def test_custom_css_and_logo(host):
    root = host(
        machine=machine_toml(nav={"logo": "brand/logo.svg"}),
        services={"app": service_toml("app", port=8088)},
    )
    www = root / "www"
    (www / "brand").mkdir(parents=True)
    (www / "brand" / "logo.svg").write_text("<svg></svg>\n", encoding="utf-8")
    (www / "custom.css").write_text("body{}\n", encoding="utf-8")

    files = render_nav_files(load(root), "<!-- H -->", UPDATED)
    page = files["www/index.html"]

    assert files["www/custom.css"] == "body{}\n"
    assert files["www/brand/logo.svg"] == "<svg></svg>\n"
    assert '<link rel="stylesheet" href="custom.css">' in page
    assert '<img src="brand/logo.svg" alt="">' in page


def test_logo_svg_default_override(host):
    root = host(services={"app": service_toml("app", port=8088)})
    (root / "www").mkdir()
    (root / "www" / "logo.svg").write_text("<svg>host</svg>\n", encoding="utf-8")

    files = render_nav_files(load(root), "<!-- H -->", UPDATED)
    assert files["www/logo.svg"] == "<svg>host</svg>\n"
    assert '<img src="logo.svg" alt="">' in files["www/index.html"]


def test_missing_logo_fails(host):
    root = host(
        machine=machine_toml(nav={"logo": "missing.svg"}),
        services={"app": service_toml("app", port=8088)},
    )
    with pytest.raises(GatewayError, match=r"nav\.logo"):
        render_nav_files(load(root), "<!-- H -->", UPDATED)


def test_logo_path_cannot_escape(host):
    root = host(
        machine=machine_toml(nav={"logo": "../logo.svg"}),
        services={"app": service_toml("app", port=8088)},
    )
    with pytest.raises(GatewayError, match="相对路径"):
        render_nav_files(load(root), "<!-- H -->", UPDATED)


def test_empty_services(host):
    _, files = _files(host)
    page = files["www/index.html"]
    data = _services_file(files)
    assert data["services"] == []
    assert "没有可显示的服务" in page
    assert 'class="card"' not in page


def test_html_and_json_escaping(host):
    _, files = _files(
        host,
        machine=machine_toml(nav={"title": "T <x>"}),
        services={
            "app": service_toml("app", port=8088, name="A & B <x>", desc="</script>")
        },
    )
    page = files["www/index.html"]
    assert "<title>T &lt;x&gt;</title>" in page
    assert "A &amp; B &lt;x&gt;" in page
    assert "&lt;/script&gt;" in page
    assert "<\\/script>" in page


def test_updated_dates_fall_back_to_mtime(host):
    root = host(services={"app": service_toml("app", port=8088)})
    dates = service_updated_dates(load(root))
    expected = (
        datetime.fromtimestamp((root / "services.d" / "app.toml").stat().st_mtime)
        .date()
        .isoformat()
    )
    assert dates == {"app": expected}


def test_updated_dates_read_git_history():
    from gateway_kit.paths import KIT_ROOT

    config = load(KIT_ROOT / "tests" / "fixtures" / "host-valid")
    dates = service_updated_dates(config)
    assert set(dates) == {"app", "coturn", "gitea", "turn"}
    for value in dates.values():
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)


def test_lan_ip_missing_uses_label_for_c(host):
    root = host(
        local=local_toml(lan_ip=None),
        services={"app": service_toml("app", port=8088)},
    )
    files = render_nav_files(load(root), "<!-- H -->", UPDATED)
    data = _page_data(files["www/index.html"])
    assert data["services"][0]["c"] == "http://demo-host.local:8088/"


def test_no_js_keeps_two_links(host):
    _, files = _files(host, services={"app": service_toml("app", port=8088)})
    page = files["www/index.html"]
    assert page.count('data-candidate="a"') == 1
    assert page.count('data-candidate="b"') == 1
    assert page.count('data-candidate="c"') == 1
    assert 'data-candidate="c" href=' in page
    assert "hidden>" in page


def test_tls_links_use_https(host):
    _, files = _files(
        host,
        machine=machine_toml(tls="internal", https_port=443),
        local=local_toml(lan_ip="192.0.2.10"),
        services={"app": service_toml("app", port=8088)},
    )
    page = files["www/index.html"]

    assert 'data-a="https://app.demo-host.local/"' in page
    assert 'data-c="https://192.0.2.10:8088/"' in page


def test_local_and_vpn_visitors_get_current_host_links(host):
    _, files = _files(
        host,
        local=local_toml(lan_ip="192.0.2.10", vpn_ip="192.0.2.11"),
        services={"app": service_toml("app", port=8088)},
    )
    page = files["www/index.html"]

    assert 'host === "localhost"' in page
    assert 'host.slice(-10) === ".localhost"' in page
    assert "return withHost(card.dataset.c, host);" in page
