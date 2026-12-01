"""compose.yaml 生成：Caddy、可选 nginx-l4、端口、挂载与健康检查。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .nginx_l4 import l4_tcp_ports, nginx_enabled, published_l4

if TYPE_CHECKING:
    from ..config import Config

CADDY_IMAGE = (
    "caddy:2-alpine@sha256:"
    "5f5c8640aae01df9654968d946d8f1a56c497f1dd5c5cda4cf95ab7c14d58648"
)
NGINX_IMAGE = (
    "nginx:alpine@sha256:"
    "7fc0fb4af7bf006aeb31aea88069976060f8f0a0a86b667126742cc17f4e31ae"
)


def render_compose(config: Config, header: str) -> str:
    machine = config.machine
    enabled = [service for service in config.services if service.enabled]

    lines = [
        header,
        "",
        "name: gateway",
        "services:",
        "  caddy:",
        f"    image: {CADDY_IMAGE}",
        "    container_name: gateway",
        "    restart: unless-stopped",
        "    ports:",
        f"      - {_quote(_port_map(machine.http_port))}",
    ]
    if machine.tls == "internal":
        lines.append(f"      - {_quote(_port_map(machine.https_port))}")
    for service in enabled:
        port = config.service_ports[service.slug]
        lines.append(f"      - {_quote(_port_map(port))}")

    lines.extend(
        [
            "    volumes:",
            f"      - {_quote('./caddy/Caddyfile:/etc/caddy/Caddyfile:ro')}",
            f"      - {_quote('./caddy/conf.d:/etc/caddy/conf.d:ro')}",
            f"      - {_quote('./www:/srv:ro')}",
        ]
    )
    for service in enabled:
        if service.root is not None:
            mount = f"{service.root.as_posix()}:/sites/{service.slug}:ro"
            lines.append(f"      - {_quote(mount)}")
    lines.extend(
        [
            f"      - {_quote('caddy_data:/data')}",
            f"      - {_quote('caddy_config:/config')}",
        ]
    )
    lines.extend(_extra_hosts(config))
    lines.extend(
        [
            "    networks:",
            "      - gateway",
            "    healthcheck:",
            '      test: ["CMD", "wget", "-q", "--spider", '
            f"{_quote(_health_url(machine.http_port))}]",
            "      interval: 30s",
            "      timeout: 3s",
            "      retries: 3",
            "      start_period: 3s",
        ]
    )

    if nginx_enabled(config):
        lines.extend(_nginx_service(config))

    lines.extend(
        [
            "",
            "volumes:",
            "  caddy_data:",
            "  caddy_config:",
            "",
            "networks:",
            "  gateway:",
            "    name: gateway",
        ]
    )
    return "\n".join(lines) + "\n"


def _nginx_service(config: Config) -> list[str]:
    tcp_ports = l4_tcp_ports(config)
    script = len(tcp_ports) != 1
    lines = [
        "  nginx-l4:",
        f"    image: {NGINX_IMAGE}",
        "    container_name: gateway-l4",
        "    restart: unless-stopped",
        "    ports:",
    ]
    for port, port_end, proto in published_l4(config):
        lines.append(f"      - {_quote(_l4_port_map(port, port_end, proto))}")

    lines.append("    volumes:")
    lines.append(f"      - {_quote('./nginx/nginx.conf:/etc/nginx/nginx.conf:ro')}")
    lines.append(f"      - {_quote('./nginx/stream.d:/etc/nginx/stream.d:ro')}")
    if script:
        mount = "./nginx/healthcheck.sh:/usr/local/bin/healthcheck.sh:ro"
        lines.append(f"      - {_quote(mount)}")
    lines.extend(_extra_hosts(config))
    lines.extend(["    networks:", "      - gateway", "    healthcheck:"])
    if script:
        lines.append('      test: ["CMD-SHELL", "sh /usr/local/bin/healthcheck.sh"]')
        timeout = "10s"
    else:
        lines.append(
            f'      test: ["CMD-SHELL", "nc -z -w 1 127.0.0.1 {tcp_ports[0]}"]'
        )
        timeout = "3s"
    lines.extend(
        [
            "      interval: 30s",
            f"      timeout: {timeout}",
            "      retries: 3",
            "      start_period: 3s",
        ]
    )
    return lines


def _extra_hosts(config: Config) -> list[str]:
    lines = ["    extra_hosts:"]
    hosts = {"host.docker.internal": "host-gateway"}
    hosts.update(config.machine.hosts)
    for alias in sorted(hosts):
        lines.append(f"      - {_quote(f'{alias}:{hosts[alias]}')}")
    return lines


def _port_map(port: int) -> str:
    return f"{port}:{port}"


def _l4_port_map(port: int, port_end: int | None, proto: str) -> str:
    if port_end is None:
        return f"{port}:{port}/{proto}"
    span = f"{port}-{port_end}"
    return f"{span}:{span}/{proto}"


def _health_url(port: int) -> str:
    suffix = "" if port == 80 else f":{port}"
    return f"http://127.0.0.1{suffix}/health"


def _quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'
