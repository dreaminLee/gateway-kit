"""容器命令编排（pytest，不启动 Docker）。"""

import argparse

import pytest

from gateway_kit import cli
from gateway_kit.errors import GatewayError
from gateway_kit.render.common import RenderResult
from tests.helpers import service_toml


def test_docker_compose_requires_rendered_file(host):
    root = host(services={"app": service_toml("app", port=8088)})
    with pytest.raises(GatewayError, match=r"compose\.yaml"):
        cli._docker_compose(root, "down")


def test_docker_compose_command(host, monkeypatch):
    root = host(services={"app": service_toml("app", port=8088)})
    target = root / "generated" / "compose.yaml"
    target.parent.mkdir()
    target.write_text("name: gateway\n", encoding="utf-8")

    calls = []

    class Result:
        returncode = 0

    def fake(command, check):
        calls.append(command)
        return Result()

    monkeypatch.setattr(cli.subprocess, "run", fake)
    cli._docker_compose(root, "down")

    assert calls == [["docker", "compose", "-f", str(target), "down"]]


def test_up_forces_recreate_when_products_changed(host, monkeypatch):
    root = host(services={"app": service_toml("app", port=8088)})
    args = argparse.Namespace(config_dir=root)
    monkeypatch.setattr(
        cli,
        "render_config",
        lambda *a, **k: RenderResult(written=("summary.txt",)),
    )
    monkeypatch.setattr(cli, "cmd_check", lambda args: 0)
    calls = []
    monkeypatch.setattr(
        cli, "_docker_compose", lambda config_dir, *flags: calls.append(flags)
    )

    assert cli.cmd_up(args) == 0
    assert calls == [("up", "-d", "--wait", "--remove-orphans", "--force-recreate")]


def test_up_without_changes_keeps_containers(host, monkeypatch):
    root = host(services={"app": service_toml("app", port=8088)})
    args = argparse.Namespace(config_dir=root)
    monkeypatch.setattr(cli, "render_config", lambda *a, **k: RenderResult())
    monkeypatch.setattr(cli, "cmd_check", lambda args: 0)
    calls = []
    monkeypatch.setattr(
        cli, "_docker_compose", lambda config_dir, *flags: calls.append(flags)
    )

    assert cli.cmd_up(args) == 0
    assert calls == [("up", "-d", "--wait", "--remove-orphans")]


def test_down_invokes_compose_down(host, monkeypatch):
    root = host(services={"app": service_toml("app", port=8088)})
    args = argparse.Namespace(config_dir=root)
    calls = []
    monkeypatch.setattr(
        cli, "_docker_compose", lambda config_dir, *flags: calls.append(flags)
    )

    assert cli.cmd_down(args) == 0
    assert calls == [("down",)]
