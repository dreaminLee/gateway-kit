"""配置加载：machine.toml、本机覆盖、services.d 与 ports.lock。"""

from __future__ import annotations

import platform
import random
import re
import socket
import subprocess
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn

from . import validate
from .errors import GatewayError
from .ports import SystemPorts, resolve_ports

_MACHINE_KEYS = {
    "label",
    "engine",
    "l4_engine",
    "tls",
    "mdns",
    "http_port",
    "https_port",
}
_NAV_KEYS = {"title", "logo", "hosts"}
_LOCAL_MACHINE_KEYS = {"lan_ip", "vpn_ip"}
_ALLOW_KEYS = {"lan", "vpn"}
_SERVICE_KEYS = {
    "slug",
    "name",
    "desc",
    "icon",
    "upstream",
    "port",
    "health",
    "root",
    "api",
    "rewrite_host",
    "l4",
    "direct_ports",
    "auth",
    "nav",
    "enabled",
}
_L4_KEYS = {"port", "port_end", "proto", "to"}
_DIRECT_KEYS = {"port", "proto"}


@dataclass(frozen=True)
class L4Allow:
    lan: tuple[str, ...]
    vpn: tuple[str, ...]


@dataclass(frozen=True)
class Machine:
    label: str
    engine: str
    l4_engine: str
    tls: str
    mdns: str
    http_port: int
    https_port: int
    lan_ip: str | None
    vpn_ip: str | None
    hosts: Mapping[str, str]
    l4_allow: L4Allow | None


@dataclass(frozen=True)
class SessionAuth:
    secret: str
    ttl: int
    users: Mapping[str, str]


@dataclass(frozen=True)
class Nav:
    title: str
    logo: str
    hosts: tuple[str, ...]


@dataclass(frozen=True)
class L4Port:
    port: int
    port_end: int | None
    proto: str
    to: str


@dataclass(frozen=True)
class DirectPort:
    port: int
    proto: str


@dataclass(frozen=True)
class Service:
    slug: str
    name: str
    desc: str
    icon: str
    upstream: str
    declared_port: int | None
    health: str | None
    root: Path | None
    api: tuple[str, ...]
    rewrite_host: str | None
    l4: tuple[L4Port, ...]
    direct_ports: tuple[DirectPort, ...]
    auth: str
    nav: bool
    enabled: bool
    source: Path
    where: str


@dataclass(frozen=True)
class Config:
    schema: int
    machine: Machine
    nav: Nav
    services: tuple[Service, ...]
    service_ports: Mapping[str, int]
    ports: Mapping[str, int]
    session_auth: SessionAuth | None
    config_dir: Path


def load_config(
    config_dir: Path,
    *,
    allocate: bool = False,
    system: SystemPorts | None = None,
    rng: random.Random | None = None,
) -> Config:
    """加载并校验主机配置。

    allocate=False 与 render --check 一致：缺锁条目直接报错。
    """
    root = Path(config_dir).expanduser().resolve()
    raw = _read_toml(root / "machine.toml", "machine.toml")
    schema = _parse_schema(raw)
    _check_keys(raw, {"schema", "machine", "nav"}, "machine.toml")

    machine_table = _table(
        _require(raw, "machine", "machine.toml"), "machine", "machine.toml"
    )
    _check_keys(machine_table, _MACHINE_KEYS, "machine.toml", "machine")

    label = _parse_label(machine_table)
    engine = _parse_choice(machine_table, "engine", "caddy", {"caddy"}, "machine.toml")
    l4_engine = _parse_choice(
        machine_table, "l4_engine", "none", {"none", "nginx"}, "machine.toml"
    )
    tls = _parse_choice(
        machine_table, "tls", "off", {"off", "internal"}, "machine.toml"
    )
    mdns = _parse_choice(
        machine_table,
        "mdns",
        "auto",
        {"auto", "per-name", "wildcard", "off"},
        "machine.toml",
    )
    http_port = validate.check_port(
        machine_table.get("http_port", 80), "http_port", "machine.toml"
    )
    https_port = validate.check_port(
        machine_table.get("https_port", 443), "https_port", "machine.toml"
    )
    if http_port == https_port:
        _fail("machine.toml", "http_port 与 https_port 不能相同")
    if 22 in (http_port, https_port):
        _fail("machine.toml", "http_port/https_port 不能占用 22（SSH）")

    nav_table = _table(raw.get("nav", {}), "nav", "machine.toml")
    _check_keys(nav_table, _NAV_KEYS, "machine.toml", "nav")
    nav_title = _str(nav_table.get("title", ""), "nav.title", "machine.toml")
    nav_logo = _str(nav_table.get("logo", ""), "nav.logo", "machine.toml")
    nav_hosts = _parse_nav_hosts(nav_table.get("hosts", []), label, "machine.toml")
    if not nav_title:
        nav_title = f"{label} 服务"

    lan_ip, vpn_ip, hosts, l4_allow, session_auth = _parse_local(root)
    services = _parse_services(root)
    lock = _read_lock(root)

    declared = {service.slug: service.declared_port for service in services}
    service_ports, final_lock = resolve_ports(
        declared,
        lock,
        http_port=http_port,
        https_port=https_port,
        allocate=allocate,
        system=system or SystemPorts.detect(),
        rng=rng,
    )

    config = Config(
        schema=schema,
        machine=Machine(
            label=label,
            engine=engine,
            l4_engine=l4_engine,
            tls=tls,
            mdns=mdns,
            http_port=http_port,
            https_port=https_port,
            lan_ip=lan_ip,
            vpn_ip=vpn_ip,
            hosts=hosts,
            l4_allow=l4_allow,
        ),
        nav=Nav(title=nav_title, logo=nav_logo, hosts=nav_hosts),
        services=services,
        service_ports=service_ports,
        ports=final_lock,
        session_auth=session_auth,
        config_dir=root,
    )
    validate.validate_config(config)
    return config


def label_from_hostname(value: str) -> str:
    normalized = re.sub(r"[^a-z0-9-]", "-", value.strip().lower())
    normalized = normalized.encode("ascii")[: validate.MAX_LABEL_BYTES].decode("ascii")
    return validate.check_dns_label(normalized, "label（由主机名推导）", "machine.toml")


def derive_label() -> str:
    return label_from_hostname(_hostname())


def _hostname() -> str:
    command = ["hostname", "-s"] if platform.system() == "Darwin" else ["hostname"]
    try:
        proc = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return socket.gethostname()
    return proc.stdout.strip() or socket.gethostname()


def _parse_schema(raw: Mapping[str, Any]) -> int:
    if "schema" not in raw:
        _fail("machine.toml", "缺少 schema 字段")
    schema = raw["schema"]
    if type(schema) is not int or schema != 1:
        _fail(
            "machine.toml",
            f"不支持的 schema：{schema!r}；本版本只支持 1，"
            "请迁移清单或切回匹配的 kit 版本",
        )
    return schema


def _parse_label(table: Mapping[str, Any]) -> str:
    value = _str(table.get("label", ""), "label", "machine.toml")
    if value:
        return validate.check_dns_label(value, "label", "machine.toml")
    return derive_label()


def _parse_nav_hosts(value: Any, label: str, where: str) -> tuple[str, ...]:
    items = _list(value, "nav.hosts", where)
    result: list[str] = []
    for index, item in enumerate(items, 1):
        alias = _str(item, f"nav.hosts 第 {index} 项", where)
        validate.check_dns_label(alias, f"nav.hosts 第 {index} 项", where)
        if alias == label:
            _fail(where, f"nav.hosts 不能与 label 相同：{alias}")
        if alias in result:
            _fail(where, f"nav.hosts 重复：{alias}")
        result.append(alias)
    return tuple(result)


def _parse_local(
    root: Path,
) -> tuple[str | None, str | None, dict[str, str], L4Allow | None, SessionAuth | None]:
    where = "machine.local.toml"
    path = root / "machine.local.toml"
    if not path.is_file():
        return None, None, {}, None, None

    raw = _read_toml(path, where)
    _check_keys(raw, {"machine", "hosts", "l4_allow", "session_auth"}, where)

    machine_table = _table(raw.get("machine", {}), "machine", where)
    _check_keys(machine_table, _LOCAL_MACHINE_KEYS, where, "machine")

    lan_ip = None
    vpn_ip = None
    if "lan_ip" in machine_table:
        lan_ip = validate.check_ipv4(machine_table["lan_ip"], "lan_ip", where)
    if "vpn_ip" in machine_table:
        vpn_ip = validate.check_ipv4(machine_table["vpn_ip"], "vpn_ip", where)

    hosts_table = _table(raw.get("hosts", {}), "hosts", where)
    hosts: dict[str, str] = {}
    for alias, address in hosts_table.items():
        validate.check_host(alias, "hosts 别名", where, allow_ip=False)
        hosts[alias] = validate.check_ip(address, f"hosts.{alias}", where)

    l4_allow = None
    if "l4_allow" in raw:
        allow_table = _table(raw["l4_allow"], "l4_allow", where)
        _check_keys(allow_table, _ALLOW_KEYS, where, "l4_allow")
        lan = _cidr_list(allow_table.get("lan", []), "l4_allow.lan", where)
        vpn = _cidr_list(allow_table.get("vpn", []), "l4_allow.vpn", where)
        if not lan and not vpn:
            _fail(where, "[l4_allow] 的 lan 与 vpn 不能同时为空")
        l4_allow = L4Allow(lan=lan, vpn=vpn)

    session_auth = None
    if "session_auth" in raw:
        table = _table(raw["session_auth"], "session_auth", where)
        _check_keys(table, {"secret", "ttl", "users"}, where, "session_auth")
        secret = _str(_require(table, "secret", where), "session_auth.secret", where)
        if len(secret) < 16:
            _fail(where, "session_auth.secret 至少 16 个字符")
        ttl = table.get("ttl", 604800)
        if type(ttl) is not int or not 300 <= ttl <= 31536000:
            _fail(where, f"session_auth.ttl 必须是 300–31536000 的整数：{ttl!r}")
        users_table = _table(table.get("users", {}), "session_auth.users", where)
        users: dict[str, str] = {}
        for user, digest in users_table.items():
            validate.check_dns_label(user, "session_auth.users 的用户名", where)
            value = _str(digest, f"session_auth.users.{user}", where)
            if not value.startswith("pbkdf2_sha256$"):
                _fail(
                    where,
                    f"session_auth.users.{user} 必须是 pbkdf2_sha256$ 开头的哈希；"
                    "运行 gateway auth-hash 生成",
                )
            users[user] = value
        session_auth = SessionAuth(secret=secret, ttl=ttl, users=users)

    return lan_ip, vpn_ip, hosts, l4_allow, session_auth


def _cidr_list(value: Any, what: str, where: str) -> tuple[str, ...]:
    items = _list(value, what, where)
    result = []
    for index, item in enumerate(items, 1):
        text = _str(item, f"{what} 第 {index} 项", where)
        result.append(validate.check_cidr(text, f"{what} 第 {index} 项", where))
    return tuple(result)


def _parse_services(root: Path) -> tuple[Service, ...]:
    directory = root / "services.d"
    if not directory.is_dir():
        return ()

    services: list[Service] = []
    seen: set[str] = set()
    for path in sorted(directory.glob("*.toml")):
        if not path.is_file():
            continue
        where = f"services.d/{path.name}"
        raw = _read_toml(path, where)
        _check_keys(raw, {"service"}, where)
        table = _table(_require(raw, "service", where), "service", where)
        _check_keys(table, _SERVICE_KEYS, where, "service")

        service = _parse_service(table, path, where, root)
        if service.slug in seen:
            _fail(where, f"slug 重复：{service.slug}")
        seen.add(service.slug)
        services.append(service)
    return tuple(services)


def _parse_service(
    table: Mapping[str, Any], path: Path, where: str, config_dir: Path
) -> Service:
    slug = validate.check_dns_label(
        _str(_require(table, "slug", where), "slug", where), "slug", where
    )
    if path.stem != slug:
        _fail(
            where,
            f"slug 必须与文件名一致（文件名 {path.stem}，清单 {slug}）",
        )

    name = _str(table.get("name", slug), "name", where) or slug
    desc = _str(table.get("desc", ""), "desc", where)
    icon = _str(table.get("icon", ""), "icon", where)

    upstream = _require(table, "upstream", where)
    validate.check_host_port(upstream, "upstream", where, allow_ip=False)

    declared_port = None
    if "port" in table:
        declared_port = validate.check_port(table["port"], "port", where)

    health = None
    if "health" in table:
        health = _str(table["health"], "health", where)

    root = None
    if "root" in table:
        raw_root = _str(table["root"], "root", where)
        if not raw_root:
            _fail(where, "root 不能为空")
        candidate = Path(raw_root).expanduser()
        if not candidate.is_absolute():
            candidate = config_dir / candidate
        candidate = candidate.resolve()
        if not candidate.is_dir():
            _fail(where, f"root 目录不存在：{candidate}")
        root = candidate

    api: tuple[str, ...] = ()
    if "api" in table:
        prefixes = _list(table["api"], "api", where)
        ordered: list[str] = []
        seen: set[str] = set()
        for index, item in enumerate(prefixes, 1):
            prefix = _str(item, f"api 第 {index} 项", where)
            if not prefix.startswith("/"):
                _fail(where, f"api 前缀必须以 / 开头：{prefix!r}")
            if prefix.endswith("/"):
                _fail(where, f"api 前缀不能以 / 结尾：{prefix!r}")
            if any(character.isspace() for character in prefix):
                _fail(where, f"api 前缀不能含空白：{prefix!r}")
            if prefix in seen:
                _fail(where, f"api 前缀重复：{prefix}")
            seen.add(prefix)
            ordered.append(prefix)
        if root is None:
            _fail(where, "配置 api 时必须同时配置 root")
        api = tuple(ordered)

    rewrite_host = None
    if "rewrite_host" in table:
        rewrite_host = _str(table["rewrite_host"], "rewrite_host", where)
        validate.check_host_port(rewrite_host, "rewrite_host", where, allow_ip=True)

    l4 = _parse_l4(table.get("l4", []), where)
    direct_ports = _parse_direct(table.get("direct_ports", []), where)

    auth = _parse_choice(table, "auth", "none", {"none", "session"}, where)
    nav = _bool(table.get("nav", True), "nav", where)
    enabled = _bool(table.get("enabled", True), "enabled", where)

    return Service(
        slug=slug,
        name=name,
        desc=desc,
        icon=icon,
        upstream=upstream,
        declared_port=declared_port,
        health=health,
        root=root,
        api=api,
        rewrite_host=rewrite_host,
        l4=l4,
        direct_ports=direct_ports,
        auth=auth,
        nav=nav,
        enabled=enabled,
        source=path,
        where=where,
    )


def _parse_l4(value: Any, where: str) -> tuple[L4Port, ...]:
    items = _list(value, "l4", where)
    result: list[L4Port] = []
    for index, item in enumerate(items, 1):
        label = f"l4 第 {index} 项"
        if not isinstance(item, dict):
            _fail(where, f"{label} 必须是表")
        _check_keys(item, _L4_KEYS, where, label)

        port = validate.check_port(
            _require(item, "port", where), f"{label} port", where
        )
        proto = validate.check_proto(
            _require(item, "proto", where), f"{label} proto", where
        )
        to = _str(_require(item, "to", where), f"{label} to", where)

        port_end = None
        if "port_end" in item:
            port_end = validate.check_port(item["port_end"], f"{label} port_end", where)
            if port_end < port:
                _fail(where, f"{label} port_end 不能小于 port")
            validate.check_host(to, f"{label} to", where, allow_ip=False)
        else:
            validate.check_host_port(to, f"{label} to", where, allow_ip=False)

        result.append(L4Port(port=port, port_end=port_end, proto=proto, to=to))
    return tuple(result)


def _parse_direct(value: Any, where: str) -> tuple[DirectPort, ...]:
    items = _list(value, "direct_ports", where)
    result: list[DirectPort] = []
    for index, item in enumerate(items, 1):
        label = f"direct_ports 第 {index} 项"
        if not isinstance(item, dict):
            _fail(where, f"{label} 必须是表")
        _check_keys(item, _DIRECT_KEYS, where, label)
        port = validate.check_port(
            _require(item, "port", where), f"{label} port", where
        )
        proto = validate.check_proto(
            _require(item, "proto", where), f"{label} proto", where
        )
        result.append(DirectPort(port=port, proto=proto))
    return tuple(result)


def _read_lock(root: Path) -> dict[str, int]:
    path = root / "ports.lock"
    if not path.is_file():
        return {}

    where = "ports.lock"
    raw = _read_toml(path, where)
    _check_keys(raw, {"ports"}, where)
    table = _table(_require(raw, "ports", where), "ports", where)

    lock: dict[str, int] = {}
    owners: dict[int, str] = {}
    for slug, value in table.items():
        validate.check_dns_label(slug, "条目名", where)
        port = validate.check_port(value, f"{slug} 的端口", where)
        if port in owners:
            _fail(where, f"端口 {port} 同时登记给 {owners[port]} 与 {slug}")
        owners[port] = slug
        lock[slug] = port
    return lock


def _read_toml(path: Path, where: str) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        _fail(where, "文件不存在")
    except OSError as exc:
        _fail(where, f"读取失败：{exc}")
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        _fail(where, f"TOML 解析失败：{exc}")


def _require(table: Mapping[str, Any], key: str, where: str) -> Any:
    if key not in table:
        _fail(where, f"缺少字段 {key}")
    return table[key]


def _table(value: Any, what: str, where: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        _fail(where, f"{what} 必须是表")
    return value


def _str(value: Any, what: str, where: str) -> str:
    if type(value) is not str:
        _fail(where, f"{what} 必须是字符串")
    return value


def _bool(value: Any, what: str, where: str) -> bool:
    if type(value) is not bool:
        _fail(where, f"{what} 必须是布尔值")
    return value


def _list(value: Any, what: str, where: str) -> list[Any]:
    if type(value) is not list:
        _fail(where, f"{what} 必须是数组")
    return value


def _parse_choice(
    table: Mapping[str, Any],
    key: str,
    default: str,
    allowed: set[str],
    where: str,
) -> str:
    value = _str(table.get(key, default), key, where)
    if value not in allowed:
        choices = "、".join(sorted(allowed))
        _fail(where, f"{key} 只能是 {choices} 之一：{value!r}")
    return value


def _check_keys(
    table: Mapping[str, Any],
    allowed: set[str],
    where: str,
    section: str | None = None,
) -> None:
    unknown = sorted(set(table) - allowed)
    if not unknown:
        return
    prefix = f"[{section}] " if section else ""
    _fail(where, f"{prefix}含未知字段：{', '.join(unknown)}")


def _fail(where: str, message: str) -> NoReturn:
    raise GatewayError(f"{where}: {message}")
