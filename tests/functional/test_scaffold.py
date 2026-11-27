"""主机仓库与服务骨架生成（pytest）。"""

import os
import stat
import subprocess
from pathlib import Path

import pytest

from gateway_kit.cli import main
from gateway_kit.errors import GatewayError
from gateway_kit.paths import KIT_ROOT
from gateway_kit.render.common import render_config
from gateway_kit.scaffold import init_host, new_service
from tests.helpers import SYSTEM


def _host(tmp_path: Path) -> Path:
    host = tmp_path / "host"
    host.mkdir()
    (host / "gateway-kit").symlink_to(KIT_ROOT, target_is_directory=True)
    return host


def test_init_creates_host_skeleton(tmp_path):
    host = _host(tmp_path)
    created = init_host(host)

    assert (host / "gateway" / "machine.toml").is_file()
    assert (host / "gateway" / "machine.local.toml").is_file()
    assert (host / "gateway" / "machine.example.toml").is_file()
    assert (host / "gateway" / "machine.local.example.toml").is_file()
    assert (host / "gateway" / "services.d").is_dir()
    assert (host / "gateway" / "www").is_dir()
    assert (host / "stacks").is_dir()
    assert (host / "docs").is_dir()
    assert (host / ".gitignore").is_file()
    assert (host / ".gitattributes").is_file()
    assert (host / ".pre-commit-config.yaml").is_file()
    assert (host / "README.md").is_file()

    wrapper = host / "gateway" / "gateway"
    assert wrapper.is_file()
    assert stat.S_IMODE(wrapper.stat().st_mode) == 0o755
    text = wrapper.read_text(encoding="utf-8")
    assert "../../../gateway-kit" not in text
    assert "gateway-kit/bin/gateway" in text
    assert "--config-dir" in text

    ignore = (host / ".gitignore").read_text(encoding="utf-8")
    assert "gateway/machine.local.toml" in ignore
    assert "gateway/generated/" in ignore
    hooks = (host / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    assert "bash gateway/gateway check" in hooks
    assert created


def test_init_does_not_overwrite(tmp_path):
    host = _host(tmp_path)
    init_host(host)
    machine = host / "gateway" / "machine.toml"
    machine.write_text("custom = true\n", encoding="utf-8")

    created = init_host(host)

    assert machine.read_text(encoding="utf-8") == "custom = true\n"
    assert created == ()


def test_init_requires_submodule(tmp_path):
    host = tmp_path / "empty"
    host.mkdir()
    with pytest.raises(GatewayError, match="submodule"):
        init_host(host)


def test_init_then_render(tmp_path):
    host = _host(tmp_path)
    init_host(host)
    machine = host / "gateway" / "machine.toml"
    machine.write_text(
        'schema = 1\n\n[machine]\nlabel = "demo-host"\n', encoding="utf-8"
    )
    result = render_config(
        host / "gateway",
        check=False,
        version="1.2.3",
        commit="abc",
        system=SYSTEM,
    )
    assert (host / "gateway" / "generated" / "summary.txt").is_file()
    assert not result.consistent
    assert render_config(
        host / "gateway",
        check=True,
        version="1.2.3",
        commit="abc",
        system=SYSTEM,
    ).consistent


def test_host_wrapper_renders_through_submodule(tmp_path):
    host = _host(tmp_path)
    init_host(host)
    machine = host / "gateway" / "machine.toml"
    machine.write_text(
        'schema = 1\n\n[machine]\nlabel = "demo-host"\n', encoding="utf-8"
    )
    wrapper = host / "gateway" / "gateway"
    rendered = subprocess.run(
        ["bash", str(wrapper), "render"],
        cwd=host,
        capture_output=True,
        text=True,
        check=False,
    )
    assert rendered.returncode == 0, rendered.stderr
    assert (host / "gateway" / "generated" / "summary.txt").is_file()
    checked = subprocess.run(
        ["bash", str(wrapper), "render", "--check"],
        cwd=host,
        capture_output=True,
        text=True,
        check=False,
    )
    assert checked.returncode == 0, checked.stderr


def test_new_service_creates_manifest_and_stack(tmp_path):
    host = _host(tmp_path)
    init_host(host)
    paths = new_service(host, "my-app")

    manifest = host / "gateway" / "services.d" / "my-app.toml"
    stack = host / "stacks" / "my-app"
    assert manifest.is_file()
    config = manifest.read_text(encoding="utf-8")
    assert 'slug     = "my-app"' in config
    assert 'name     = "My App"' in config
    assert 'upstream = "my-app:3000"' in config
    assert "# port" in config
    assert stack.is_dir()
    assert (stack / "compose.yaml").is_file()
    assert (stack / ".env.example").is_file()
    assert not (stack / ".env").exists()
    compose = (stack / "compose.yaml").read_text(encoding="utf-8")
    assert "name: my-app" in compose
    assert "external: true" in compose
    assert "name: gateway" in compose
    assert paths


def test_new_service_rejects_existing_and_invalid(tmp_path):
    host = _host(tmp_path)
    init_host(host)
    new_service(host, "app")
    with pytest.raises(GatewayError, match="已存在"):
        new_service(host, "app")
    with pytest.raises(GatewayError, match="DNS label"):
        new_service(host, "Bad Slug")


def test_new_service_requires_init(tmp_path):
    host = _host(tmp_path)
    with pytest.raises(GatewayError, match="init"):
        new_service(host, "app")


def test_cli_init_and_new_service(tmp_path, monkeypatch):
    host = _host(tmp_path)
    monkeypatch.chdir(host)

    assert main(["init"]) == 0
    assert (host / "gateway" / "machine.toml").is_file()
    assert main(["new-service", "web"]) == 0
    assert (host / "gateway" / "services.d" / "web.toml").is_file()
    assert (host / "stacks" / "web" / "compose.yaml").is_file()


def test_pre_commit_resolves_host_root(tmp_path):
    host = tmp_path / "host"
    hook = host / "gateway-kit" / "hooks" / "pre-commit"
    hook.parent.mkdir(parents=True)
    hook.write_text((KIT_ROOT / "hooks" / "pre-commit").read_text(), encoding="utf-8")
    gateway = host / "gateway" / "gateway"
    gateway.parent.mkdir()
    marker = host / "checked"
    gateway.write_text(f"#!/bin/sh\ntouch {marker}\n", encoding="utf-8")
    gateway.chmod(0o755)

    result = subprocess.run(
        ["sh", str(hook)],
        cwd=host,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert marker.exists()


def test_hook_and_templates_are_sane():
    hook = KIT_ROOT / "hooks" / "pre-commit"
    result = subprocess.run(
        ["bash", "-n", str(hook)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr
    text = hook.read_text(encoding="utf-8")
    assert "gateway/gateway" in text
    assert " check" in text

    for name in (
        "templates/machine/gateway/machine.example.toml",
        "templates/machine/gateway/machine.local.example.toml",
        "templates/service/service.toml",
        "templates/service/stack/compose.yaml",
    ):
        content = (KIT_ROOT / name).read_text(encoding="utf-8")
        assert "/Users/" not in content
        assert os.path.expanduser("~") not in content
