"""测试夹具：用字典拼 TOML、构造临时主机仓库、加载配置。"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

from gateway_kit.config import Config, load_config
from gateway_kit.ports import SystemPorts

SYSTEM = SystemPorts(ephemeral=(32768, 60999), listening=frozenset())

_UNSET = object()


def _key(key: str) -> str:
    if key and all(character.isalnum() or character in "_-" for character in key):
        return key
    return json.dumps(key, ensure_ascii=False)


def _value(value: Any) -> str:
    if type(value) is bool:
        return "true" if value else "false"
    if type(value) is int:
        return str(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        if not value:
            return "[]"
        if isinstance(value[0], dict):
            items = []
            for item in value:
                inner = ", ".join(
                    f"{_key(name)} = {_value(field)}" for name, field in item.items()
                )
                items.append("{ " + inner + " }")
            return "[ " + ", ".join(items) + " ]"
        return "[" + ", ".join(_value(item) for item in value) + "]"
    raise TypeError(f"测试夹具不支持的值：{value!r}")


def toml_dumps(data: dict[str, Any]) -> str:
    lines: list[str] = []
    for name, value in data.items():
        if not isinstance(value, dict):
            lines.append(f"{_key(name)} = {_value(value)}")
    for name, value in data.items():
        if not isinstance(value, dict):
            continue
        nested = {
            field: field_value
            for field, field_value in value.items()
            if isinstance(field_value, dict)
        }
        flat = {
            field: field_value
            for field, field_value in value.items()
            if not isinstance(field_value, dict)
        }
        if flat or not nested:
            if lines:
                lines.append("")
            lines.append(f"[{_key(name)}]")
            for field, field_value in flat.items():
                lines.append(f"{_key(field)} = {_value(field_value)}")
        for field, section in nested.items():
            if lines:
                lines.append("")
            lines.append(f"[{_key(name)}.{_key(field)}]")
            for inner, inner_value in section.items():
                lines.append(f"{_key(inner)} = {_value(inner_value)}")
    return "\n".join(lines) + "\n"


def machine_toml(
    *,
    schema: Any = 1,
    nav: dict[str, Any] | None = None,
    **fields: Any,
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "machine": {
            "label": "demo-host",
            "engine": "caddy",
            "l4_engine": "none",
            "tls": "off",
            "mdns": "auto",
            "http_port": 80,
            "https_port": 443,
        },
        "nav": {"title": "", "logo": ""},
    }
    if schema is not None:
        data = {"schema": schema, **data}
    data["machine"].update(fields)
    if nav:
        data["nav"].update(nav)
    return data


def local_toml(
    *,
    lan_ip: str | None = "192.0.2.10",
    vpn_ip: str | None = None,
    hosts: dict[str, str] | None = None,
    l4_allow: Any = _UNSET,
    session_auth: dict[str, Any] | None = None,
) -> dict[str, Any]:
    data: dict[str, Any] = {"machine": {}}
    if lan_ip is not None:
        data["machine"]["lan_ip"] = lan_ip
    if vpn_ip is not None:
        data["machine"]["vpn_ip"] = vpn_ip
    if hosts is not None:
        data["hosts"] = hosts
    if l4_allow is _UNSET:
        l4_allow = {"lan": ["192.0.2.0/24"]}
    if l4_allow is not None:
        data["l4_allow"] = l4_allow
    if session_auth is not None:
        data["session_auth"] = session_auth
    return data


def service_toml(slug: str, **fields: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "service": {
            "slug": slug,
            "name": slug.replace("-", " ").title(),
            "upstream": f"{slug}:3000",
        }
    }
    data["service"].update(fields)
    return data


def write_host(
    root: Path,
    *,
    machine: dict[str, Any] | None = None,
    local: Any = _UNSET,
    services: dict[str, dict[str, Any]] | None = None,
    lock: dict[str, int] | None = None,
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "machine.toml").write_text(
        toml_dumps(machine or machine_toml()), encoding="utf-8"
    )

    if local is _UNSET:
        local = local_toml()
    if local is not None:
        (root / "machine.local.toml").write_text(toml_dumps(local), encoding="utf-8")

    if services:
        services_dir = root / "services.d"
        services_dir.mkdir(exist_ok=True)
        for name, data in services.items():
            (services_dir / f"{name}.toml").write_text(
                toml_dumps(data), encoding="utf-8"
            )

    (root / "web").mkdir(exist_ok=True)

    if lock is not None:
        (root / "ports.lock").write_text(toml_dumps({"ports": lock}), encoding="utf-8")
    return root


def load(
    root: Path,
    *,
    allocate: bool = False,
    system: SystemPorts | None = None,
    rng: random.Random | None = None,
) -> Config:
    return load_config(
        root,
        allocate=allocate,
        system=system or SYSTEM,
        rng=rng,
    )
