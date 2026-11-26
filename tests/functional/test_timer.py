"""巡检定时器安装与巡逻脚本（pytest）。"""

import stat
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from gateway_kit import timer
from gateway_kit.cli import main
from gateway_kit.errors import GatewayError
from gateway_kit.timer import install_timer, render_patrol_script


def _host(tmp_path: Path) -> Path:
    root = tmp_path / "host" / "gateway"
    root.mkdir(parents=True)
    (root / "gateway").write_text("#!/bin/sh\n", encoding="utf-8")
    (root / "machine.toml").write_text(
        'schema = 1\n\n[machine]\nlabel = "demo-host"\n', encoding="utf-8"
    )
    return root


def _fake_run():
    calls = []

    class Completed:
        returncode = 0
        stderr = b""
        stdout = ""

    def run(command, **kwargs):
        calls.append(command)
        return Completed()

    return calls, run


def test_patrol_runs_check_then_verify(tmp_path):
    script = render_patrol_script(tmp_path / "gateway space" / "gateway")
    assert "check" in script
    assert "verify" in script
    assert "check_status=$?" in script
    assert "wrapper=" in script
    assert "gateway space" in script


def test_install_linux_writes_units(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    calls, fake = _fake_run()
    monkeypatch.setattr(timer.subprocess, "run", fake)
    root = _host(tmp_path)
    home = tmp_path / "home"

    paths = install_timer(root, system="Linux", home=home)

    script, service, timer_unit = paths
    assert script == home / ".local/share/gateway-kit/patrol.sh"
    assert service == home / ".config/systemd/user/gateway-kit-patrol.service"
    assert timer_unit == home / ".config/systemd/user/gateway-kit-patrol.timer"
    assert stat.S_IMODE(script.stat().st_mode) == 0o755
    assert str(root / "gateway") in script.read_text(encoding="utf-8")
    assert str(script) in service.read_text(encoding="utf-8")
    assert "OnCalendar=daily" in timer_unit.read_text(encoding="utf-8")
    assert ["systemctl", "--user", "daemon-reload"] in calls
    assert [
        "systemctl",
        "--user",
        "enable",
        "--now",
        "gateway-kit-patrol.timer",
    ] in calls
    assert "enable-linger 未生效" in capsys.readouterr().out


def test_install_macos_writes_plist(tmp_path, monkeypatch):
    calls, fake = _fake_run()
    monkeypatch.setattr(timer.subprocess, "run", fake)
    root = _host(tmp_path)
    home = tmp_path / "home"

    paths = install_timer(root, system="Darwin", home=home)

    script, plist = paths
    assert script == (
        home / "Library" / "Application Support" / "gateway-kit" / "patrol.sh"
    )
    assert plist == (home / "Library" / "LaunchAgents" / "io.gateway-kit.patrol.plist")
    tree = ET.parse(plist)
    root_element = tree.getroot()
    values = [
        element.text
        for element in root_element.iter()
        if element.tag in ("string", "integer")
    ]
    assert "io.gateway-kit.patrol" in values
    assert "86400" in values
    assert str(script) in values
    assert any(command[:2] == ["launchctl", "bootstrap"] for command in calls)


def test_cli_timer_install(tmp_path, monkeypatch):
    root = _host(tmp_path)
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    _calls, fake = _fake_run()
    monkeypatch.setattr(timer.subprocess, "run", fake)

    code = main(["--config-dir", str(root), "timer", "install"])

    assert code == 0
    assert (
        home / "Library" / "LaunchAgents" / "io.gateway-kit.patrol.plist"
    ).is_file() or (
        home / ".config" / "systemd" / "user" / "gateway-kit-patrol.timer"
    ).is_file()


def test_install_requires_wrapper(tmp_path):
    with pytest.raises(GatewayError, match="包装脚本"):
        install_timer(tmp_path / "missing", system="Linux", home=tmp_path)


def test_install_rejects_other_systems(tmp_path):
    root = _host(tmp_path)
    with pytest.raises(GatewayError, match="不支持"):
        install_timer(root, system="Windows", home=tmp_path)
