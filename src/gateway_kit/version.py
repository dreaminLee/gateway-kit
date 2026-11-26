"""版本与 commit 标识。

生成物首行需要 `<version> <commit>`；测试用环境变量固定两个值。
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from .paths import KIT_ROOT


def read_version(kit_root: Path | None = None) -> str:
    override = os.environ.get("GATEWAY_KIT_VERSION")
    if override:
        return override
    root = kit_root or KIT_ROOT
    try:
        value = (root / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return "0.0.0"
    return value or "0.0.0"


def read_commit(kit_root: Path | None = None) -> str:
    override = os.environ.get("GATEWAY_KIT_COMMIT")
    if override:
        return override
    root = kit_root or KIT_ROOT
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    commit = proc.stdout.strip()
    if proc.returncode == 0 and commit:
        return commit
    return "unknown"
