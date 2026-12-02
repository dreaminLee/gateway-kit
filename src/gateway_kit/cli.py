"""命令行入口与子命令分发。"""

from __future__ import annotations

import argparse
import subprocess
import sys
import unittest
from pathlib import Path

from .config import load_config
from .errors import GatewayError
from .paths import KIT_ROOT, find_config_dir
from .render.common import render_config
from .version import read_commit, read_version


def build_parser() -> argparse.ArgumentParser:
    version = f"gateway-kit {read_version()} {read_commit()}"
    parser = argparse.ArgumentParser(
        prog="gateway",
        description="按主机仓库清单渲染并运行网关。",
    )
    parser.add_argument(
        "--config-dir",
        type=Path,
        metavar="DIR",
        help="机器配置所在目录（默认在当前目录或其 gateway/ 子目录查找）",
    )
    parser.add_argument("--version", action="version", version=version)

    commands = parser.add_subparsers(dest="command", required=True, metavar="命令")

    commands.add_parser("check", help="运行门禁检查")

    render = commands.add_parser("render", help="渲染产物")
    render.add_argument("--check", action="store_true", help="只比对生成物，不写盘")
    render.add_argument("--diff", action="store_true", help="打印逐文件差异")

    commands.add_parser("up", help="按当前生成物重建网关容器")
    commands.add_parser("down", help="停止网关容器")

    verify = commands.add_parser("verify", help="探测网关入口")
    verify_target = verify.add_mutually_exclusive_group()
    verify_target.add_argument("--target", metavar="IP", help="直接探测该地址")
    verify_target.add_argument(
        "--external", metavar="SSH_HOST", help="在远端主机上发起探测"
    )

    mdns = commands.add_parser("mdns", help="mDNS 发布器")
    mdns_commands = mdns.add_subparsers(
        dest="mdns_command", required=True, metavar="操作"
    )
    mdns_serve = mdns_commands.add_parser("serve", help="启动发布器")
    mdns_serve.add_argument(
        "--ipv6",
        action="store_true",
        help="通配应答器同时发布全局 IPv6 AAAA 记录",
    )

    hash_cmd = commands.add_parser("auth-hash", help="生成 session 鉴权用的口令哈希")
    hash_cmd.add_argument("--user", default="", help="用户名（可省略，仅用于提示）")
    hash_cmd.add_argument("--password", default="", help="口令；省略时从标准输入读取")
    commands.add_parser("init", help="生成主机仓库骨架")

    new_service = commands.add_parser("new-service", help="生成服务骨架")
    new_service.add_argument("slug", help="服务标识")

    timer = commands.add_parser("timer", help="巡检定时器")
    timer_commands = timer.add_subparsers(
        dest="timer_command", required=True, metavar="操作"
    )
    timer_commands.add_parser("install", help="安装定时器")

    return parser


def run_gate_tests() -> None:
    """只跑 tests/gate 下的标准库单测；功能测试用 pytest，不进入宿主门禁。"""
    tests_dir = KIT_ROOT / "tests" / "gate"
    suite = unittest.TestLoader().discover(str(tests_dir), top_level_dir=str(KIT_ROOT))
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    if result.testsRun == 0:
        raise GatewayError(f"未发现门禁单测：{tests_dir}")
    if not result.wasSuccessful():
        raise GatewayError("门禁单测失败")
    print(f"门禁单测：{result.testsRun} 项通过")


def _config_dir(args: argparse.Namespace) -> Path:
    config_dir = find_config_dir(args.config_dir, Path.cwd())
    if config_dir is None:
        raise GatewayError(
            "找不到 machine.toml；用 --config-dir 指定主机仓库的 gateway/ 目录"
        )
    return config_dir


def cmd_check(args: argparse.Namespace) -> int:
    config_dir = find_config_dir(args.config_dir, Path.cwd())
    if config_dir is None and Path.cwd().resolve() != KIT_ROOT:
        raise GatewayError(
            "找不到 machine.toml；用 --config-dir 指定主机仓库的 gateway/ 目录"
        )

    config = load_config(config_dir) if config_dir is not None else None
    run_gate_tests()

    if config is not None:
        assert config_dir is not None
        result = render_config(config_dir, check=True, config=config)
        if not result.consistent:
            raise GatewayError("生成物与清单不一致；运行 gateway render")
        enabled = sum(1 for service in config.services if service.enabled)
        print(f"配置目录：{config_dir}")
        print(
            f"machine {config.machine.label}："
            f"{len(config.services)} 个服务，{enabled} 个启用"
        )
    print("check 通过")
    return 0


def cmd_render(args: argparse.Namespace) -> int:
    config_dir = _config_dir(args)
    result = render_config(config_dir, check=args.check, diff=args.diff)

    if args.check:
        if result.consistent:
            print("生成物一致")
            return 0
        return 1

    if result.written:
        print(f"已写入 {len(result.written)} 个生成物")
    if result.removed:
        print(f"已删除 {len(result.removed)} 个过期产物")
    if result.lock_written:
        print("已更新 ports.lock")
    if not (result.written or result.removed or result.lock_written):
        print("生成物无变化")
    return 0


def _docker_compose(config_dir: Path, *arguments: str) -> None:
    compose_file = config_dir / "generated" / "compose.yaml"
    if not compose_file.is_file():
        raise GatewayError("未找到 generated/compose.yaml；先运行 gateway render")
    command = ["docker", "compose", "-f", str(compose_file), *arguments]
    try:
        result = subprocess.run(command, check=False)
    except OSError as exc:
        raise GatewayError(f"无法执行 docker compose：{exc}") from exc
    if result.returncode != 0:
        raise GatewayError(f"docker compose 退出码 {result.returncode}")


def cmd_up(args: argparse.Namespace) -> int:
    config_dir = _config_dir(args)
    _docker_compose(
        config_dir,
        "up",
        "-d",
        "--wait",
        "--remove-orphans",
        "--force-recreate",
    )
    print("网关已启动")
    return 0


def cmd_down(args: argparse.Namespace) -> int:
    config_dir = _config_dir(args)
    _docker_compose(config_dir, "down")
    print("网关已停止")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    from .verify import render_table, run_verify, write_report

    config_dir = _config_dir(args)
    config = load_config(config_dir)
    result = run_verify(config, target=args.target, external=args.external)
    print(render_table(result), end="")
    try:
        report = write_report(config, result)
    except OSError as exc:
        raise GatewayError(f"写入 report.txt 失败：{exc}") from exc
    print(f"报告：{report}")
    return 0 if not result.failed else 1


def _host_root(args: argparse.Namespace) -> Path:
    if args.config_dir is not None:
        path = Path(args.config_dir).expanduser().resolve()
        return path.parent if path.name == "gateway" else path
    return Path.cwd().resolve()


def cmd_auth_hash(args: argparse.Namespace) -> int:
    import getpass
    import hashlib
    import secrets

    password = args.password
    if not password:
        password = getpass.getpass("口令：")
        if password != getpass.getpass("再输一次："):
            print("两次输入不一致", file=sys.stderr)
            return 2
    if not password:
        print("口令不能为空", file=sys.stderr)
        return 2
    salt = secrets.token_hex(8)
    iterations = 200_000
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode(), salt.encode(), iterations
    ).hex()
    value = f"pbkdf2_sha256${iterations}${salt}${digest}"
    if args.user:
        print(f"{args.user} = {value}")
    else:
        print(value)
    return 0


def cmd_init(args: argparse.Namespace) -> int:
    from .scaffold import init_host

    host_root = _host_root(args)
    created = init_host(host_root)
    for path in created:
        print(path)
    if not created:
        print("主机仓库骨架已存在，未覆盖任何文件")
    else:
        print(
            f"已生成 {len(created)} 个文件；"
            "编辑 gateway/machine.local.toml 后运行 render"
        )
    return 0


def cmd_new_service(args: argparse.Namespace) -> int:
    from .scaffold import new_service

    paths = new_service(_host_root(args), args.slug)
    for path in paths:
        print(path)
    print(f"服务 {args.slug} 已生成；修改清单与 stacks/{args.slug}/ 后再 render")
    return 0


def cmd_timer(args: argparse.Namespace) -> int:
    if args.timer_command != "install":
        print(f"gateway: timer {args.timer_command} 尚未实现", file=sys.stderr)
        return 2
    config_dir = _config_dir(args)
    from .timer import install_timer

    paths = install_timer(config_dir)
    for path in paths:
        print(path)
    return 0


def cmd_mdns(args: argparse.Namespace) -> int:
    if args.mdns_command != "serve":
        print(f"gateway: mdns {args.mdns_command} 尚未实现", file=sys.stderr)
        return 2
    config_dir = _config_dir(args)
    config = load_config(config_dir)
    from .mdns import serve

    serve(config, ipv6=args.ipv6)
    return 0


COMMANDS = {
    "auth-hash": cmd_auth_hash,
    "check": cmd_check,
    "render": cmd_render,
    "up": cmd_up,
    "down": cmd_down,
    "verify": cmd_verify,
    "mdns": cmd_mdns,
    "init": cmd_init,
    "new-service": cmd_new_service,
    "timer": cmd_timer,
}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    handler = COMMANDS.get(args.command)
    if handler is None:
        print(f"gateway: 未知子命令 {args.command}", file=sys.stderr)
        return 2

    try:
        return handler(args)
    except GatewayError as exc:
        print(f"gateway: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
