"""仓库路径与配置目录解析。"""

from __future__ import annotations

from pathlib import Path

from .errors import GatewayError

KIT_ROOT = Path(__file__).resolve().parents[2]


def find_config_dir(explicit: Path | None, cwd: Path) -> Path | None:
    """返回含 machine.toml 的配置目录。

    显式指定时目录必须存在且含 machine.toml，否则报错。
    未指定时依次尝试 cwd 与 cwd/gateway，都没有则返回 None。
    """
    if explicit is not None:
        path = explicit.expanduser().resolve()
        if not path.is_dir():
            raise GatewayError(f"配置目录不存在：{path}")
        if not (path / "machine.toml").is_file():
            raise GatewayError(f"配置目录缺少 machine.toml：{path}")
        return path

    root = cwd.expanduser().resolve()
    for candidate in (root, root / "gateway"):
        if (candidate / "machine.toml").is_file():
            return candidate
    return None
