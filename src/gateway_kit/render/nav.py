"""导航页与 services.json 生成。"""

from __future__ import annotations

import html
import json
import re
import subprocess
from collections.abc import Mapping
from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from ..errors import GatewayError
from ..paths import KIT_ROOT
from .urls import display_url, http_url, https_url

if TYPE_CHECKING:
    from ..config import Config, Service

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_SVG = (
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" '
    'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" '
    'aria-hidden="true">{}</svg>'
)
_ICONS = {
    "git": (
        '<circle cx="6" cy="6" r="2"/><circle cx="6" cy="18" r="2"/>'
        '<circle cx="18" cy="8" r="2"/><path d="M6 8v8"/>'
        '<path d="M8 6h5a3 3 0 0 1 3 3v1"/>'
    ),
    "code": '<polyline points="8 6 3 12 8 18"/><polyline points="16 6 21 12 16 18"/>',
    "media": '<path d="M8 5v14l11-7z" fill="currentColor" stroke="none"/>',
    "note": '<path d="M6 3h9l4 4v14H6z"/><path d="M15 3v5h5"/>',
    "download": ('<path d="M12 3v12"/><path d="m7 10 5 5 5-5"/><path d="M5 21h14"/>'),
    "desktop": (
        '<rect x="3" y="4" width="18" height="12" rx="2"/>'
        '<path d="M8 20h8"/><path d="M12 16v4"/>'
    ),
    "chat": '<path d="M4 5h16v11H8l-4 4z"/>',
    "web": (
        '<circle cx="12" cy="12" r="8"/><path d="M4 12h16"/>'
        '<path d="M12 4a13 13 0 0 1 0 16a13 13 0 0 1 0-16"/>'
    ),
    "server": (
        '<rect x="4" y="4" width="16" height="7" rx="2"/>'
        '<rect x="4" y="13" width="16" height="7" rx="2"/>'
    ),
    "lock": (
        '<rect x="5" y="10" width="14" height="10" rx="2"/>'
        '<path d="M8 10V7a4 4 0 0 1 8 0v3"/>'
    ),
}
_DEFAULT_ICON = '<rect x="4" y="4" width="16" height="16" rx="3"/>'
_DEFAULT_LOGO = _SVG.format(
    '<rect x="3" y="4" width="18" height="12" rx="2"/>'
    '<path d="M8 20h8"/><path d="M12 16v4"/>'
)


def render_nav_files(
    config: Config, header: str, updated: Mapping[str, str]
) -> dict[str, str]:
    entries = _entries(config, updated)
    cards = "\n".join(_card(entry) for entry in entries if entry["nav"])
    empty = "" if cards else '<p class="notice">没有可显示的服务。</p>'
    page_data = {
        "schema": 1,
        "label": config.machine.label,
        "http_port": config.machine.http_port,
        "services": entries,
    }
    services_data = {
        "schema": 1,
        "label": config.machine.label,
        "services": entries,
    }
    logo, logo_files = _logo(config)
    custom_css, css_files = _custom_css(config)

    page = _template()
    replacements = {
        "{{HEADER}}": header,
        "{{TITLE}}": html.escape(config.nav.title),
        "{{LOGO}}": logo,
        "{{CUSTOM_CSS}}": custom_css,
        "{{SERVICES_JSON}}": _inline_json(page_data),
        "{{PAGE_IP}}": (
            f'data-lan-ip="{html.escape(config.machine.lan_ip or "", quote=True)}"'
            f' data-vpn-ip="{html.escape(config.machine.vpn_ip or "", quote=True)}"'
        ),
        "{{CARDS}}": cards,
        "{{EMPTY}}": empty,
    }
    for marker, value in replacements.items():
        page = page.replace(marker, value)

    files = {
        "www/index.html": page,
        "www/services.json": json.dumps(services_data, ensure_ascii=False, indent=2)
        + "\n",
    }
    files.update(css_files)
    files.update(logo_files)
    return files


def service_updated_dates(config: Config) -> dict[str, str]:
    return {
        service.slug: _updated_date(service, config.config_dir)
        for service in config.services
        if service.enabled
    }


def _entries(config: Config, updated: Mapping[str, str]) -> list[dict[str, object]]:
    label = config.machine.label
    http_port = config.machine.http_port
    entries: list[dict[str, object]] = []
    for service in config.services:
        if not service.enabled:
            continue
        port = config.service_ports[service.slug]
        c_host = config.machine.lan_ip or f"{label}.local"
        if config.machine.tls == "internal":
            a_url = https_url(
                f"{service.slug}.{label}.local", config.machine.https_port
            )
            b_url = https_url(
                f"{service.slug}-{label}.local", config.machine.https_port
            )
            c_url = https_url(c_host, port)
        else:
            a_url = http_url(f"{service.slug}.{label}.local", http_port)
            b_url = http_url(f"{service.slug}-{label}.local", http_port)
            c_url = http_url(c_host, port)
        entries.append(
            {
                "slug": service.slug,
                "name": service.name,
                "desc": service.desc,
                "icon": service.icon,
                "port": port,
                "nav": service.nav,
                "updated": updated.get(service.slug, ""),
                "a": a_url,
                "b": b_url,
                "c": c_url,
            }
        )
    entries.sort(key=lambda entry: str(entry["slug"]))
    return entries


def _card(entry: Mapping[str, object]) -> str:
    slug = html.escape(str(entry["slug"]), quote=True)
    name = html.escape(str(entry["name"]))
    desc = html.escape(str(entry["desc"]))
    updated = html.escape(str(entry["updated"]))
    port = entry["port"]
    a = html.escape(str(entry["a"]), quote=True)
    b = html.escape(str(entry["b"]), quote=True)
    c = html.escape(str(entry["c"]), quote=True)
    icon = _icon(str(entry["icon"]))
    a_text = html.escape(display_url(str(entry["a"])))
    b_text = html.escape(display_url(str(entry["b"])))
    c_text = html.escape(display_url(str(entry["c"])))
    return "\n".join(
        [
            f'<article class="card" data-slug="{slug}" data-port="{port}"'
            f' data-a="{a}" data-b="{b}" data-c="{c}"'
            f' data-updated="{updated}">',
            '  <div class="card-top">',
            f'    <div class="icon" aria-hidden="true">{icon}</div>',
            '    <div class="info">',
            f'      <div class="name">{name}</div>',
            f'      <div class="desc">{desc}</div>',
            f'      <div class="meta">更新 {updated}</div>',
            "    </div>",
            '    <div class="status" data-state="idle" aria-live="polite">',
            '      <span class="dot" aria-hidden="true"></span>',
            '      <span class="status-text">未探测</span>',
            "    </div>",
            "  </div>",
            f'  <a class="entry" data-candidate="a" href="{a}">'
            f'<span class="chip">A</span><span class="url">{a_text}</span></a>',
            f'  <a class="entry" data-candidate="b" href="{b}">'
            f'<span class="chip">B</span><span class="url">{b_text}</span></a>',
            f'  <a class="entry" data-candidate="c" href="{c}" hidden>'
            f'<span class="chip">C</span><span class="url">{c_text}</span></a>',
            "</article>",
        ]
    )


def _icon(value: str) -> str:
    if not value:
        return _SVG.format(_DEFAULT_ICON)
    shape = _ICONS.get(value)
    if shape is not None:
        return _SVG.format(shape)
    return html.escape(value)


def _logo(config: Config) -> tuple[str, dict[str, str]]:
    www = config.config_dir / "www"
    relative = config.nav.logo.strip()
    if not relative and (www / "logo.svg").is_file():
        relative = "logo.svg"
    if not relative:
        return _DEFAULT_LOGO, {}

    path = Path(relative)
    if path.is_absolute() or not path.parts or ".." in path.parts:
        raise GatewayError("nav.logo 必须是 gateway/www 下的相对路径")
    source = www / path
    if not source.is_file():
        raise GatewayError(f"nav.logo 不存在：{source}")
    try:
        text = source.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise GatewayError(f"nav.logo 读取失败：{source}（{exc}）") from exc

    marker = html.escape(path.as_posix(), quote=True)
    return f'<img src="{marker}" alt="">', {f"www/{path.as_posix()}": text}


def _custom_css(config: Config) -> tuple[str, dict[str, str]]:
    source = config.config_dir / "www" / "custom.css"
    if not source.is_file():
        return "", {}
    try:
        text = source.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise GatewayError(f"custom.css 读取失败：{source}（{exc}）") from exc
    return '<link rel="stylesheet" href="custom.css">', {"www/custom.css": text}


def _updated_date(service: Service, config_dir: Path) -> str:
    try:
        relative = service.source.relative_to(config_dir).as_posix()
    except ValueError:
        relative = service.source.name
    try:
        result = subprocess.run(
            [
                "git",
                "-C",
                str(config_dir),
                "log",
                "-1",
                "--format=%cI",
                "--",
                relative,
            ],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        result = None
    if result is not None and result.returncode == 0:
        value = result.stdout.strip().split("T", 1)[0]
        if _DATE.fullmatch(value):
            return value
    try:
        return datetime.fromtimestamp(service.source.stat().st_mtime).date().isoformat()
    except OSError:
        return date.today().isoformat()


def _template() -> str:
    path = KIT_ROOT / "assets" / "www" / "index.html"
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise GatewayError(f"导航页模板读取失败：{path}（{exc}）") from exc


def _inline_json(data: Mapping[str, object]) -> str:
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return text.replace("</", "<\\/")
