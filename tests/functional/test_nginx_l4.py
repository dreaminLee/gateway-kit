"""nginx-l4 stream 生成与 sidecar compose（pytest）。"""

import re

from gateway_kit.render.common import build_plan, render_config
from gateway_kit.render.compose import NGINX_IMAGE, render_compose
from gateway_kit.render.nginx_l4 import (
    l4_tcp_ports,
    nginx_enabled,
    render_healthcheck,
    render_nginx_conf,
    render_stream_conf,
)
from gateway_kit.render.summary import render_summary
from tests.helpers import (
    SYSTEM,
    load,
    local_toml,
    machine_toml,
    service_toml,
    toml_dumps,
)

TCP = [{"port": 2222, "proto": "tcp", "to": "app:22"}]
UDP_RANGE = [
    {
        "port": 52000,
        "port_end": 52100,
        "proto": "udp",
        "to": "coturn",
    }
]


def _config(host, *, entries=None, local=None, l4_engine="nginx", **fields):
    entries = TCP if entries is None else entries
    return load(
        host(
            machine=machine_toml(l4_engine=l4_engine, **fields),
            local=local if local is not None else local_toml(),
            services={"app": service_toml("app", port=8088, l4=entries)},
        )
    )


def test_nginx_image_is_pinned():
    assert re.fullmatch(r"nginx:alpine@sha256:[0-9a-f]{64}", NGINX_IMAGE)


def test_nginx_conf_has_stream_and_resolver(host):
    config = _config(host)
    text = render_nginx_conf(config, "# H")

    assert text.startswith("# H\n")
    assert "user nginx;" in text
    assert "resolver 127.0.0.11 valid=30s ipv6=off;" in text
    assert "log_format l4" in text
    assert "$session_time" in text
    assert "include /etc/nginx/stream.d/*.conf;" in text


def test_fixed_tcp_server_without_allow(host):
    config = _config(host, local=local_toml(l4_allow=None))
    text = render_stream_conf(config, config.services[0], "# H")

    assert text.startswith("# H\n")
    assert "listen 2222;" in text
    assert "set $up app:22;" in text
    assert "proxy_pass $up;" in text
    assert "proxy_timeout 1h;" in text
    assert "allow " not in text
    assert "deny all" not in text


def test_udp_range_uses_server_port(host):
    config = _config(host, entries=UDP_RANGE)
    text = render_stream_conf(config, config.services[0], "# H")

    assert "listen 52000-52100 udp;" in text
    assert "set $up coturn;" in text
    assert "proxy_pass $up:$server_port;" in text


def test_allow_and_deny(host):
    config = _config(
        host,
        local=local_toml(
            l4_allow={
                "lan": ["192.0.2.0/24"],
                "vpn": ["192.0.2.128/25"],
            }
        ),
    )
    text = render_stream_conf(config, config.services[0], "# H")

    assert "allow 192.0.2.0/24;" in text
    assert "allow 192.0.2.128/25;" in text
    assert "deny all;" in text


def test_no_l4_means_no_sidecar(host):
    config = load(
        host(
            machine=machine_toml(l4_engine="nginx"),
            services={"app": service_toml("app", port=8088)},
        )
    )
    assert nginx_enabled(config) is False
    assert l4_tcp_ports(config) == ()
    plan = build_plan(
        config, version="1.2.3", commit="abc", updated={"app": "2026-01-01"}
    )
    assert not [path for path in plan if path.startswith("nginx/")]
    assert "nginx-l4:" not in render_compose(config, "# H")


def test_single_tcp_port_uses_inline_healthcheck(host):
    config = _config(host)
    assert render_healthcheck(config, "# H") is None

    compose = render_compose(config, "# H")
    assert '"nc -z -w 1 127.0.0.1 2222"' in compose
    assert "healthcheck.sh" not in compose

    plan = build_plan(
        config, version="1.2.3", commit="abc", updated={"app": "2026-01-01"}
    )
    assert "nginx/healthcheck.sh" not in plan


def test_multiple_tcp_ports_generate_healthcheck(host):
    entries = [
        {"port": 2222, "proto": "tcp", "to": "app:22"},
        {"port": 2223, "proto": "tcp", "to": "app:22"},
    ]
    config = _config(host, entries=entries)
    script = render_healthcheck(config, "# H")

    assert script is not None
    assert script.startswith("# H\n")
    assert "for port in 2222 2223; do" in script
    assert 'nc -z -w 1 127.0.0.1 "$port"' in script

    compose = render_compose(config, "# H")
    assert "sh /usr/local/bin/healthcheck.sh" in compose
    assert "./nginx/healthcheck.sh:/usr/local/bin/healthcheck.sh:ro" in compose
    assert "timeout: 10s" in compose


def test_udp_only_healthcheck_validates_config(host):
    config = _config(host, entries=UDP_RANGE)
    script = render_healthcheck(config, "# H")

    assert script is not None
    assert "nginx -t" in script
    assert "nc -z" not in script


def test_compose_publishes_l4_ports(host):
    entries = [
        {"port": 2222, "proto": "tcp", "to": "app:22"},
        {
            "port": 52000,
            "port_end": 52100,
            "proto": "udp",
            "to": "coturn",
        },
    ]
    config = _config(
        host,
        entries=entries,
        local=local_toml(hosts={"alias-host": "192.0.2.10"}),
    )
    compose = render_compose(config, "# H")

    assert "  nginx-l4:" in compose
    assert f"    image: {NGINX_IMAGE}" in compose
    assert "    container_name: gateway-l4" in compose
    assert '"2222:2222/tcp"' in compose
    assert '"52000-52100:52000-52100/udp"' in compose
    assert "./nginx/nginx.conf:/etc/nginx/nginx.conf:ro" in compose
    assert "./nginx/stream.d:/etc/nginx/stream.d:ro" in compose
    assert '"host.docker.internal:host-gateway"' in compose
    assert '"alias-host:192.0.2.10"' in compose
    assert "      - gateway" in compose


def test_build_plan_includes_nginx_products(host):
    config = _config(host)
    plan = build_plan(
        config, version="1.2.3", commit="abc", updated={"app": "2026-01-01"}
    )

    assert "nginx/nginx.conf" in plan
    assert "nginx/stream.d/app.conf" in plan


def test_removing_l4_cleans_products(host):
    root = host(
        machine=machine_toml(l4_engine="nginx"),
        services={
            "app": service_toml("app", port=8088, l4=TCP),
        },
    )
    render_config(
        root,
        check=False,
        version="1.2.3",
        commit="abc",
        system=SYSTEM,
    )
    (root / "services.d" / "app.toml").write_text(
        toml_dumps(service_toml("app", port=8088)), encoding="utf-8"
    )

    result = render_config(
        root,
        check=False,
        version="1.2.3",
        commit="abc",
        system=SYSTEM,
    )

    assert "nginx/nginx.conf" in result.removed
    assert "nginx/stream.d/app.conf" in result.removed
    assert "nginx-l4:" not in (root / "generated" / "compose.yaml").read_text(
        encoding="utf-8"
    )
    assert (root / "generated.prev" / "nginx" / "stream.d" / "app.conf").is_file()


def test_summary_marks_missing_source_restriction(host):
    config = _config(host, local=local_toml(l4_allow=None))
    text = render_summary(config, "# H")
    assert "l4:" in text
    assert "app: 2222/tcp -> app:22" in text
    assert "未配置来源限制" in text


def test_summary_marks_ranges_best_effort(host):
    config = _config(host, entries=UDP_RANGE)
    text = render_summary(config, "# H")
    assert "coturn（同端口，best-effort）" in text


def test_summary_lists_allow_cidrs(host):
    config = _config(
        host,
        local=local_toml(l4_allow={"lan": ["192.0.2.0/24"], "vpn": ["192.0.2.128/25"]}),
    )
    text = render_summary(config, "# H")
    assert "来源限制: 192.0.2.0/24, 192.0.2.128/25" in text
