"""generated/mdns/names.txt 生成。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..config import Config


def render_mdns_names(config: Config) -> str:
    label = config.machine.label
    lines = [f"{label}.local"]
    for alias in config.nav.hosts:
        lines.append(f"{alias}.{label}.local")
        lines.append(f"{alias}-{label}.local")
    for service in config.services:
        if not service.enabled:
            continue
        lines.append(f"{service.slug}.{label}.local")
        lines.append(f"{service.slug}-{label}.local")
    return "\n".join(lines) + "\n"
