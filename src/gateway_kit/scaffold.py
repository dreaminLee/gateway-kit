"""主机仓库与服务骨架生成。"""

from __future__ import annotations

import shutil
from pathlib import Path

from . import validate
from .errors import GatewayError
from .paths import KIT_ROOT


def init_host(host_root: Path, *, kit_root: Path = KIT_ROOT) -> tuple[Path, ...]:
    host_root = host_root.expanduser().resolve()
    kit = host_root / "gateway-kit" / "bin" / "gateway"
    if not kit.is_file():
        raise GatewayError(f"找不到 {kit}；先在主机仓库添加 gateway-kit submodule")
    template = kit_root / "templates" / "machine"
    if not template.is_dir():
        raise GatewayError(f"找不到主机模板：{template}")

    created: list[Path] = []
    for source in sorted(template.rglob("*")):
        relative = source.relative_to(template)
        destination = host_root / relative
        if source.is_dir():
            destination.mkdir(parents=True, exist_ok=True)
            continue
        if destination.exists():
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        if relative.as_posix() == "gateway/gateway":
            destination.chmod(0o755)
        created.append(destination)

    examples = (
        ("gateway/machine.example.toml", "gateway/machine.toml"),
        ("gateway/machine.local.example.toml", "gateway/machine.local.toml"),
    )
    for source_name, target_name in examples:
        source = host_root / source_name
        target = host_root / target_name
        if source.is_file() and not target.exists():
            shutil.copy2(source, target)
            created.append(target)
    return tuple(created)


def new_service(
    host_root: Path, slug: str, *, kit_root: Path = KIT_ROOT
) -> tuple[Path, ...]:
    host_root = host_root.expanduser().resolve()
    slug = validate.check_dns_label(slug, "slug", "new-service")
    config_dir = host_root / "gateway"
    if not (config_dir / "machine.toml").is_file():
        raise GatewayError(f"{config_dir} 尚未初始化；先运行 gateway init")
    template = kit_root / "templates" / "service"
    if not template.is_dir():
        raise GatewayError(f"找不到服务模板：{template}")

    config_path = config_dir / "services.d" / f"{slug}.toml"
    stack_dir = host_root / "stacks" / slug
    if config_path.exists() or stack_dir.exists():
        raise GatewayError(f"服务已存在：{slug}")

    name = slug.replace("-", " ").title()
    replacements = {"{{SLUG}}": slug, "{{NAME}}": name}

    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(
        _render(template / "service.toml", replacements), encoding="utf-8"
    )
    stack_dir.mkdir(parents=True)
    created: list[Path] = [config_path]
    for source in sorted((template / "stack").rglob("*")):
        relative = source.relative_to(template / "stack")
        destination = stack_dir / relative
        if source.is_dir():
            destination.mkdir(parents=True, exist_ok=True)
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(_render(source, replacements), encoding="utf-8")
        created.append(destination)
    return tuple(created)


def _render(path: Path, replacements: dict[str, str]) -> str:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise GatewayError(f"读取模板失败：{path}（{exc}）") from exc
    for marker, value in replacements.items():
        text = text.replace(marker, value)
    return text
