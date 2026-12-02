"""字段格式与跨服务校验。

本模块只在类型检查时依赖 config，避免配置模块与校验模块循环导入。
"""

from __future__ import annotations

import ipaddress
import re
from typing import TYPE_CHECKING, NoReturn

from .errors import GatewayError

if TYPE_CHECKING:
    from .config import Config

MAX_LABEL_BYTES = 63
PROTOCOLS = frozenset({"tcp", "udp"})

_DNS_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_HOST = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def _error(where: str, message: str) -> NoReturn:
    raise GatewayError(f"{where}: {message}")


def check_dns_label(value: str, what: str, where: str) -> str:
    if type(value) is not str:
        _error(where, f"{what} 必须是字符串")
    if len(value.encode("utf-8")) > MAX_LABEL_BYTES:
        _error(where, f"{what} 超过 63 字节：{value!r}")
    if not _DNS_LABEL.fullmatch(value):
        _error(
            where,
            f"{what} 必须是小写 DNS label"
            f"（字母、数字、连字符，首尾非连字符）：{value!r}",
        )
    return value


def check_port(value: int, what: str, where: str) -> int:
    if type(value) is not int:
        _error(where, f"{what} 必须是整数")
    if not 1 <= value <= 65535:
        _error(where, f"{what} 必须在 1–65535 之间：{value}")
    return value


def check_proto(value: str, what: str, where: str) -> str:
    if type(value) is not str or value not in PROTOCOLS:
        _error(where, f'{what} 只能是 "tcp" 或 "udp"：{value!r}')
    return value


def check_host(value: str, what: str, where: str, *, allow_ip: bool) -> str:
    if type(value) is not str or not _HOST.fullmatch(value):
        _error(where, f"{what} 必须是主机名：{value!r}")
    if not allow_ip:
        try:
            ipaddress.ip_address(value)
        except ValueError:
            pass
        else:
            _error(where, f"{what} 不得写裸 IP：{value}")
    return value


def check_host_port(
    value: str, what: str, where: str, *, allow_ip: bool
) -> tuple[str, int]:
    if type(value) is not str:
        _error(where, f"{what} 必须是字符串")
    host, separator, port_text = value.rpartition(":")
    if not separator or not host or not port_text:
        _error(where, f"{what} 必须是 主机:端口：{value!r}")
    if ":" in host:
        _error(where, f"{what} 不支持 IPv6 字面量：{value!r}")
    check_host(host, what, where, allow_ip=allow_ip)
    if not port_text.isdigit():
        _error(where, f"{what} 的端口必须是数字：{value!r}")
    port = int(port_text)
    return host, check_port(port, f"{what} 的端口", where)


def check_ipv4(value: str, what: str, where: str) -> str:
    if type(value) is not str:
        _error(where, f"{what} 必须是字符串")
    try:
        ipaddress.IPv4Address(value)
    except ValueError:
        _error(where, f"{what} 必须是 IPv4 地址：{value!r}")
    return value


def check_ip(value: str, what: str, where: str) -> str:
    if type(value) is not str:
        _error(where, f"{what} 必须是字符串")
    try:
        ipaddress.ip_address(value)
    except ValueError:
        _error(where, f"{what} 必须是 IP 地址：{value!r}")
    return value


def check_cidr(value: str, what: str, where: str) -> str:
    if type(value) is not str:
        _error(where, f"{what} 必须是字符串")
    try:
        ipaddress.ip_network(value, strict=False)
    except ValueError:
        _error(where, f"{what} 必须是 CIDR：{value!r}")
    return value


def validate_config(config: Config) -> None:
    machine = config.machine

    if machine.tls == "internal" and machine.lan_ip is None:
        _error(
            "machine.local.toml",
            'tls = "internal" 需要 lan_ip：IP 入口的证书与 default_sni 都按它生成',
        )

    for alias in config.nav.hosts:
        combined = f"{alias}-{machine.label}"
        if len(combined.encode("utf-8")) > MAX_LABEL_BYTES:
            _error(
                "machine.toml",
                f"nav.hosts 的 {combined!r} 超过 63 字节；缩短 label 或别名",
            )
        if any(service.slug == alias for service in config.services):
            _error(
                "machine.toml",
                f"nav.hosts 的 {alias!r} 与同名服务冲突；换一个别名",
            )

    for service in config.services:
        if service.auth == "session":
            if config.session_auth is None:
                _error(
                    service.where,
                    'auth = "session" 需要 machine.local.toml 的 [session_auth]'
                    "（secret、users）",
                )
            elif not config.session_auth.users:
                _error(
                    "machine.local.toml",
                    "session_auth.users 不能为空；运行 gateway auth-hash 生成哈希",
                )
        combined = f"{service.slug}-{machine.label}"
        if len(combined.encode("utf-8")) > MAX_LABEL_BYTES:
            _error(
                service.where,
                f"{combined!r} 超过 63 字节；缩短 label 或 slug",
            )
        if service.l4 and service.direct_ports:
            _error(service.where, "同一服务不能同时声明 l4 与 direct_ports")
        if service.l4 and machine.l4_engine != "nginx":
            _error(
                service.where,
                f'l4 需要 machine.l4_engine = "nginx"；当前为 "{machine.l4_engine}"，'
                "可改用 direct_ports",
            )

    _check_port_claims(config)
    _check_lock_reuse(config)


def _check_port_claims(config: Config) -> None:
    claims: dict[tuple[str, int], str] = {}

    def claim(proto: str, port: int, owner: str) -> None:
        key = (proto, port)
        previous = claims.get(key)
        if previous is not None:
            _error(
                "machine.toml",
                f"端口冲突：{proto}/{port} 同时被 {previous} 与 {owner} 使用",
            )
        claims[key] = owner

    machine = config.machine
    claim("tcp", machine.http_port, "machine.http_port")
    claim("tcp", machine.https_port, "machine.https_port")
    claim("tcp", 22, "SSH 22")

    for service in config.services:
        port = config.service_ports[service.slug]
        claim("tcp", port, f"{service.where} 的 C 端口")
        for entry in service.l4:
            last = entry.port_end if entry.port_end is not None else entry.port
            for value in range(entry.port, last + 1):
                claim(entry.proto, value, f"{service.where} 的 l4 {value}")
        for direct in service.direct_ports:
            claim(
                direct.proto,
                direct.port,
                f"{service.where} 的 direct_port {direct.port}",
            )


def _check_lock_reuse(config: Config) -> None:
    for service in config.services:
        if service.declared_port is None:
            continue
        for owner, port in config.ports.items():
            if owner == service.slug:
                continue
            if port == service.declared_port:
                _error(
                    service.where,
                    f"端口 {port} 仍被 ports.lock 的 {owner} 保留，不能复用；"
                    "先手工删除该条目",
                )
