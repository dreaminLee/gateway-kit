"""compose.yaml 生成：Caddy 服务、端口、挂载、别名与健康检查。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..config import Config

CADDY_IMAGE = (
    "caddy:2-alpine@sha256:"
    "5f5c8640aae01df9654968d946d8f1a56c497f1dd5c5cda4cf95ab7c14d58648"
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
            "    extra_hosts:",
        ]
    )
    hosts = {"host.docker.internal": "host-gateway"}
    hosts.update(machine.hosts)
    for alias in sorted(hosts):
        lines.append(f"      - {_quote(f'{alias}:{hosts[alias]}')}")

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


def _port_map(port: int) -> str:
    return f"{port}:{port}"


def _health_url(port: int) -> str:
    suffix = "" if port == 80 else f":{port}"
    return f"http://127.0.0.1{suffix}/health"


def _quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'
