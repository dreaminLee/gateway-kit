"""summary.txt：人读的 A/B/C 入口一览。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..config import Config


def render_summary(config: Config, header: str) -> str:
    machine = config.machine
    label = machine.label
    http_port = machine.http_port

    lines = [
        header,
        "",
        f"machine: {label}",
        f"gateway: {_url(f'{label}.local', http_port)}/",
    ]
    if machine.lan_ip is not None:
        lines.append(f"lan: {_url(machine.lan_ip, http_port)}/")
    if machine.vpn_ip is not None:
        lines.append(f"vpn: {_url(machine.vpn_ip, http_port)}/")

    enabled = [service for service in config.services if service.enabled]
    if not enabled:
        lines.extend(["", "services: (none)"])
        return "\n".join(lines) + "\n"

    lines.append("")
    for service in enabled:
        port = config.service_ports[service.slug]
        lines.append(f"{service.slug}:")
        lines.append(f"  A: {_url(f'{service.slug}.{label}.local', http_port)}/")
        lines.append(f"  B: {_url(f'{service.slug}-{label}.local', http_port)}/")
        c_host = machine.lan_ip or f"{label}.local"
        lines.append(f"  C: {_url(c_host, port)}/")
        if machine.vpn_ip is not None:
            lines.append(f"  C(vpn): {_url(machine.vpn_ip, port)}/")

    return "\n".join(lines) + "\n"


def _url(host: str, port: int) -> str:
    suffix = "" if port == 80 else f":{port}"
    return f"http://{host}{suffix}"
