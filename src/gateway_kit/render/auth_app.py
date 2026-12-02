"""把 gateway_auth 的源码内联进生成物。"""

from __future__ import annotations

from pathlib import Path


def auth_app_source() -> str:
    """返回鉴权服务源码；它会被渲染成 generated/auth/app.py 并在容器里执行。"""
    path = Path(__file__).resolve().parents[2] / "gateway_auth" / "app.py"
    return path.read_text(encoding="utf-8")
