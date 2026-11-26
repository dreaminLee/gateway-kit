"""巡检定时器：生成并安装系统用户级 timer / LaunchAgent。"""

from __future__ import annotations

import os
import platform
import shlex
import subprocess
from pathlib import Path

from .errors import GatewayError
from .paths import KIT_ROOT


def render_patrol_script(wrapper: Path) -> str:
    return f"""#!/bin/sh
set -u
wrapper={shlex.quote(str(wrapper))}
"$wrapper" check
check_status=$?
"$wrapper" verify
verify_status=$?
[ "$check_status" -eq 0 ] && [ "$verify_status" -eq 0 ]
"""


def install_timer(
    config_dir: Path,
    *,
    system: str | None = None,
    home: Path | None = None,
) -> tuple[Path, ...]:
    system = system or platform.system()
    home = home or Path.home()
    wrapper = config_dir / "gateway"
    if not wrapper.is_file():
        raise GatewayError(
            f"找不到主机包装脚本：{wrapper}；在主机仓库的 gateway/ 下运行"
        )

    if system == "Darwin":
        data = home / "Library" / "Application Support" / "gateway-kit"
        logs = home / "Library" / "Logs"
        script = data / "patrol.sh"
        plist = home / "Library" / "LaunchAgents" / "io.gateway-kit.patrol.plist"
        _write(script, render_patrol_script(wrapper), 0o755)
        logs.mkdir(parents=True, exist_ok=True)
        text = (
            _template("io.gateway-kit.patrol.plist")
            .replace("@PATROL_SCRIPT@", str(script))
            .replace("@LOG_PATH@", str(logs / "gateway-kit-patrol.log"))
        )
        _write(plist, text, 0o644)
        _run(
            ["launchctl", "bootout", f"gui/{os.getuid()}", str(plist)],
            required=False,
        )
        _run(
            ["launchctl", "bootstrap", f"gui/{os.getuid()}", str(plist)],
            required=True,
        )
        _run(
            [
                "launchctl",
                "enable",
                f"gui/{os.getuid()}/io.gateway-kit.patrol",
            ],
            required=True,
        )
        return (script, plist)

    if system == "Linux":
        config_home = Path(os.environ.get("XDG_CONFIG_HOME", home / ".config"))
        data_home = Path(os.environ.get("XDG_DATA_HOME", home / ".local" / "share"))
        script = data_home / "gateway-kit" / "patrol.sh"
        unit_dir = config_home / "systemd" / "user"
        service = unit_dir / "gateway-kit-patrol.service"
        timer = unit_dir / "gateway-kit-patrol.timer"
        _write(script, render_patrol_script(wrapper), 0o755)
        _write(
            service,
            _template("gateway-kit-patrol.service").replace(
                "@PATROL_SCRIPT@", str(script)
            ),
            0o644,
        )
        _write(timer, _template("gateway-kit-patrol.timer"), 0o644)
        _run(["systemctl", "--user", "daemon-reload"], required=True)
        user = os.environ.get("USER", "")
        if user:
            _run(["loginctl", "enable-linger", user], required=False)
            if _linger(user) != "yes":
                print("警告：enable-linger 未生效；巡检 timer 只在用户会话期间运行")
        _run(
            ["systemctl", "--user", "enable", "--now", "gateway-kit-patrol.timer"],
            required=True,
        )
        return (script, service, timer)

    raise GatewayError(f"timer install 不支持当前系统：{system}")


def _linger(user: str) -> str | None:
    try:
        result = subprocess.run(
            ["loginctl", "show-user", user, "-p", "Linger"],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    value = result.stdout.strip()
    return value.split("=", 1)[-1] if value else None


def _template(name: str) -> str:
    path = KIT_ROOT / "assets" / "units" / name
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise GatewayError(f"读取定时器模板失败：{path}（{exc}）") from exc


def _write(path: Path, text: str, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(mode)


def _run(command: list[str], *, required: bool) -> None:
    try:
        result = subprocess.run(command, check=False, capture_output=True)
    except OSError as exc:
        if required:
            raise GatewayError(f"执行 {command[0]} 失败：{exc}") from exc
        return
    if required and result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip()
        raise GatewayError(
            f"{' '.join(command)} 退出码 {result.returncode}"
            + (f"：{detail}" if detail else "")
        )
