"""compose.yaml 生成（pytest）。"""

import re

from gateway_kit.render.compose import CADDY_IMAGE, render_compose
from tests.helpers import load, local_toml, machine_toml, service_toml


def test_image_is_pinned():
    assert re.fullmatch(r"caddy:2-alpine@sha256:[0-9a-f]{64}", CADDY_IMAGE)


def test_ports_and_healthcheck(host):
    root = host(
        machine=machine_toml(http_port=18080),
        services={
            "app": service_toml("app", port=8088),
            "hidden": service_toml("hidden", port=8089, enabled=False),
        },
    )
    text = render_compose(load(root), "# H")

    assert text.startswith("# H\n")
    assert '"18080:18080"' in text
    assert '"8088:8088"' in text
    assert "8089:8089" not in text
    assert '"http://127.0.0.1:18080/health"' in text


def test_ports_for_default_http_port(host):
    root = host(services={"app": service_toml("app", port=8088)})
    text = render_compose(load(root), "# H")
    assert '"80:80"' in text
    assert "http://127.0.0.1/health" in text


def test_mounts_aliases_and_network(host):
    root = host(
        local=local_toml(
            hosts={"jellyfin-host": "192.0.2.10", "app-host": "192.0.2.11"}
        ),
        services={"app": service_toml("app", port=8088, root="web")},
    )
    text = render_compose(load(root), "# H")

    assert '"./caddy/Caddyfile:/etc/caddy/Caddyfile:ro"' in text
    assert '"./caddy/conf.d:/etc/caddy/conf.d:ro"' in text
    assert '"./www:/srv:ro"' in text
    assert f'"{root / "web"}:/sites/app:ro"' in text
    assert '"host.docker.internal:host-gateway"' in text
    assert '"app-host:192.0.2.11"' in text
    assert '"jellyfin-host:192.0.2.10"' in text
    assert "      - gateway" in text
    assert "  gateway:\n    name: gateway" in text
    assert "  caddy_data:" in text
    assert "  caddy_config:" in text


def test_container_name_and_restart(host):
    root = host(services={"app": service_toml("app", port=8088)})
    text = render_compose(load(root), "# H")
    assert "    container_name: gateway" in text
    assert "    restart: unless-stopped" in text
