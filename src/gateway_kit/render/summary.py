"""summary.txt：人读的 A/B/C 入口一览。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .urls import http_url, https_url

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
        f"gateway: {http_url(f'{label}.local', http_port)}",
    ]
    if machine.lan_ip is not None:
        lines.append(f"lan: {http_url(machine.lan_ip, http_port)}")
    if machine.vpn_ip is not None:
        lines.append(f"vpn: {http_url(machine.vpn_ip, http_port)}")
    for alias in config.nav.hosts:
        a = http_url(f"{alias}.{label}.local", http_port)
        b = http_url(f"{alias}-{label}.local", http_port)
        lines.append(f"gateway {alias}: {a} / {b}")

    enabled = [service for service in config.services if service.enabled]
    if not enabled:
        lines.extend(["", "services: (none)"])
        return "\n".join(lines) + "\n"

    lines.append("")
    internal = machine.tls == "internal"
    for service in enabled:
        port = config.service_ports[service.slug]
        lines.append(f"{service.slug}:")
        if internal:
            lines.append(
                f"  A: {https_url(f'{service.slug}.{label}.local', machine.https_port)}"
            )
            lines.append(
                f"  B: {https_url(f'{service.slug}-{label}.local', machine.https_port)}"
            )
            c_host = machine.lan_ip or f"{label}.local"
            lines.append(f"  C: {https_url(c_host, port)}")
        else:
            lines.append(f"  A: {http_url(f'{service.slug}.{label}.local', http_port)}")
            lines.append(f"  B: {http_url(f'{service.slug}-{label}.local', http_port)}")
            c_host = machine.lan_ip or f"{label}.local"
            lines.append(f"  C: {http_url(c_host, port)}")
        if machine.vpn_ip is not None:
            vpn_url = (
                https_url(machine.vpn_ip, port)
                if internal
                else http_url(machine.vpn_ip, port)
            )
            lines.append(f"  C(vpn): {vpn_url}")

    direct = [service for service in enabled if service.direct_ports]
    if direct:
        lines.extend(["", "direct:"])
        for service in direct:
            ports = ", ".join(
                f"{entry.port}/{entry.proto}" for entry in service.direct_ports
            )
            lines.append(f"  {service.slug}: {ports}")

    l4_services = [service for service in enabled if service.l4]
    if l4_services:
        lines.extend(["", "l4:"])
        for service in l4_services:
            for entry in service.l4:
                if entry.port_end is None:
                    span = str(entry.port)
                    target = entry.to
                else:
                    span = f"{entry.port}-{entry.port_end}"
                    target = f"{entry.to}（同端口，best-effort）"
                lines.append(f"  {service.slug}: {span}/{entry.proto} -> {target}")
        if machine.l4_allow is None:
            lines.append("  来源限制: 未配置来源限制")
        else:
            allowed = ", ".join((*machine.l4_allow.lan, *machine.l4_allow.vpn))
            lines.append(f"  来源限制: {allowed}")

    return "\n".join(lines) + "\n"
