"""nginx stream 生成：L4 转发、来源限制与健康检查脚本。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..config import Config, Service

TAB = "    "


def nginx_enabled(config: Config) -> bool:
    return config.machine.l4_engine == "nginx" and any(
        service.enabled and service.l4 for service in config.services
    )


def l4_services(config: Config) -> tuple[Service, ...]:
    return tuple(
        service for service in config.services if service.enabled and service.l4
    )


def published_l4(config: Config) -> tuple[tuple[int, int | None, str], ...]:
    result: list[tuple[int, int | None, str]] = []
    for service in l4_services(config):
        for entry in service.l4:
            result.append((entry.port, entry.port_end, entry.proto))
    return tuple(result)


def l4_tcp_ports(config: Config) -> tuple[int, ...]:
    ports: list[int] = []
    for service in l4_services(config):
        for entry in service.l4:
            if entry.proto != "tcp":
                continue
            last = entry.port_end if entry.port_end is not None else entry.port
            ports.extend(range(entry.port, last + 1))
    return tuple(ports)


def render_nginx_conf(config: Config, header: str) -> str:
    lines = [
        header,
        "",
        "user nginx;",
        "worker_processes auto;",
        "error_log /var/log/nginx/error.log notice;",
        "pid /var/run/nginx.pid;",
        "",
        "events {",
        "    worker_connections 1024;",
        "}",
        "",
        "stream {",
        "    resolver 127.0.0.11 valid=30s ipv6=off;",
        "    log_format l4 '$remote_addr [$time_local] $server_port'",
        "                  ' -> $upstream_addr $status $bytes_sent'",
        "                  ' $bytes_received $session_time';",
        "    access_log /dev/stdout l4;",
        "",
        "    include /etc/nginx/stream.d/*.conf;",
        "}",
    ]
    return "\n".join(lines) + "\n"


def render_stream_conf(config: Config, service: Service, header: str) -> str:
    blocks: list[list[str]] = []
    for entry in service.l4:
        listen = f"listen {entry.port}"
        if entry.port_end is not None:
            listen += f"-{entry.port_end}"
        if entry.proto == "udp":
            listen += " udp"
        listen += ";"

        lines = ["server {", f"{TAB}{listen}"]
        if entry.port_end is None:
            lines.append(f"{TAB}set $up {entry.to};")
            lines.append(f"{TAB}proxy_pass $up;")
        else:
            lines.append(f"{TAB}set $up {entry.to};")
            lines.append(f"{TAB}proxy_pass $up:$server_port;")
        lines.append(f"{TAB}proxy_timeout 1h;")
        if config.machine.l4_allow is not None:
            for cidr in config.machine.l4_allow.lan:
                lines.append(f"{TAB}allow {cidr};")
            for cidr in config.machine.l4_allow.vpn:
                lines.append(f"{TAB}allow {cidr};")
            lines.append(f"{TAB}deny all;")
        lines.append("}")
        blocks.append(lines)

    body = "\n\n".join("\n".join(block) for block in blocks)
    return f"{header}\n\n{body}\n"


def render_healthcheck(config: Config, header: str) -> str | None:
    ports = l4_tcp_ports(config)
    if len(ports) == 1:
        return None

    lines = [header, "set -eu"]
    if ports:
        lines.append("for port in " + " ".join(str(port) for port in ports) + "; do")
        lines.append('    nc -z -w 1 127.0.0.1 "$port"')
        lines.append("done")
    else:
        lines.append("nginx -t")
    return "\n".join(lines) + "\n"
