"""mDNS 发布器：macOS 逐名注册与 Linux/WSL 通配应答。"""

from __future__ import annotations

import contextlib
import ipaddress
import platform
import shutil
import signal
import socket
import struct
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass

from .config import Config
from .errors import GatewayError

MULTICAST_ADDRESS = "224.0.0.251"
MULTICAST_PORT = 5353
GATEWAY_SERVICE = "_gateway-kit._tcp"
TYPE_A = 1
TYPE_AAAA = 28
TYPE_ANY = 255
CLASS_IN = 1
CLASS_MASK = 0x7FFF
CACHE_FLUSH = 0x8000
RECORD_TTL = 120
POLL_SECONDS = 5


@dataclass(frozen=True)
class Query:
    identifier: int
    flags: int
    name: str
    qtype: int
    qclass: int
    question: bytes


def effective_mode(requested: str, system: str | None = None) -> str:
    system = system or platform.system()
    if requested == "auto":
        return "per-name" if system == "Darwin" else "wildcard"
    return requested


def serve(
    config: Config,
    *,
    ipv6: bool = False,
    system: str | None = None,
) -> None:
    system = system or platform.system()
    mode = effective_mode(config.machine.mdns, system)
    if mode == "off":
        print("mDNS：已关闭，不发布名字")
        return
    if mode == "per-name":
        if system != "Darwin":
            raise GatewayError(
                "per-name 只支持 macOS 的 dns-sd；Linux/WSL 用 wildcard 或 auto"
            )
        _with_sigterm(_serve_per_name, config)
        return
    if mode != "wildcard":
        raise GatewayError(f"未知的 mdns 模式：{mode}")
    if system == "Darwin":
        raise GatewayError(
            "wildcard 会占用 5353，macOS 的端口由 "
            "mDNSResponder 持有；用 per-name 或 auto"
        )
    _with_sigterm(_serve_wildcard, config, ipv6)


def lan_ipv4(config: Config) -> str | None:
    return config.machine.lan_ip or primary_ipv4()


def primary_ipv4() -> str | None:
    for target in ("192.0.2.1", "8.8.8.8"):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect((target, 80))
            address = str(sock.getsockname()[0])
        except OSError:
            continue
        finally:
            sock.close()
        if address and not address.startswith("127."):
            return address
    try:
        answers = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    except OSError:
        return None
    for answer in answers:
        raw = answer[4][0]
        if not isinstance(raw, str):
            continue
        if not raw.startswith("127.") and not raw.startswith("169.254."):
            return raw
    return None


def global_ipv6() -> str | None:
    try:
        answers = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET6)
    except OSError:
        return None
    for answer in answers:
        raw = answer[4][0]
        if not isinstance(raw, str):
            continue
        address = raw.split("%", 1)[0]
        try:
            parsed = ipaddress.IPv6Address(address)
        except ValueError:
            continue
        if parsed.is_global and not parsed.is_multicast:
            return str(parsed)
    return None


def read_names(config: Config) -> tuple[str, ...]:
    path = config.config_dir / "generated" / "mdns" / "names.txt"
    if not path.is_file():
        raise GatewayError(f"未找到 {path}；先运行 gateway render")
    names = tuple(
        dict.fromkeys(
            line.strip()
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        )
    )
    if not names:
        raise GatewayError(f"{path} 为空；先运行 gateway render")
    return names


def registration_command(name: str, ip: str, http_port: int) -> list[str]:
    instance = name[:-6] if name.endswith(".local") else name
    return [
        "dns-sd",
        "-P",
        instance,
        GATEWAY_SERVICE,
        "local",
        str(http_port),
        name,
        ip,
    ]


def build_query(name: str, qtype: int = TYPE_A) -> bytes:
    labels = b""
    for part in name.rstrip(".").split("."):
        labels += bytes([len(part)]) + part.encode("ascii")
    return (
        struct.pack("!HHHHHH", 0, 0, 1, 0, 0, 0)
        + labels
        + b"\x00"
        + struct.pack("!HH", qtype, CLASS_IN)
    )


def response_ipv4(data: bytes) -> tuple[str, ...]:
    if len(data) < 12:
        return ()
    _identifier, _flags, questions, answers = struct.unpack("!HHHH", data[:8])
    offset = 12
    try:
        for _ in range(questions):
            _name, offset = _read_name(data, offset)
            offset += 4
        addresses: list[str] = []
        for _ in range(answers):
            _name, offset = _read_name(data, offset)
            if offset + 10 > len(data):
                break
            record_type, _record_class, _ttl, length = struct.unpack(
                "!HHIH", data[offset : offset + 10]
            )
            offset += 10
            if offset + length > len(data):
                break
            payload = data[offset : offset + length]
            offset += length
            if record_type == TYPE_A and length == 4:
                addresses.append(socket.inet_ntoa(payload))
        return tuple(addresses)
    except ValueError:
        return ()


def parse_query(data: bytes) -> Query:
    if len(data) < 12:
        raise ValueError("DNS 报文过短")
    identifier, flags, questions = struct.unpack("!HHH", data[:6])
    if flags & 0x8000:
        raise ValueError("这是响应报文")
    if questions != 1:
        raise ValueError("只支持单问题查询")
    name, offset = _read_name(data, 12)
    if offset + 4 > len(data):
        raise ValueError("问题段不完整")
    qtype, qclass = struct.unpack("!HH", data[offset : offset + 4])
    end = offset + 4
    return Query(
        identifier=identifier,
        flags=flags,
        name=name,
        qtype=qtype,
        qclass=qclass,
        question=data[12:end],
    )


def build_response(query: Query, ipv4: str, ipv6: str | None = None) -> bytes:
    answers: list[bytes] = []
    if query.qtype in (TYPE_A, TYPE_ANY):
        answers.append(_record(TYPE_A, socket.inet_aton(ipv4)))
    if query.qtype in (TYPE_AAAA, TYPE_ANY) and ipv6 is not None:
        answers.append(_record(TYPE_AAAA, socket.inet_pton(socket.AF_INET6, ipv6)))

    question = query.question
    if len(question) >= 2:
        question = question[:-2] + struct.pack("!H", CLASS_IN)
    header = struct.pack("!HHHHHH", query.identifier, 0x8400, 1, len(answers), 0, 0)
    return header + question + b"".join(answers)


def matches_name(name: str, label: str) -> bool:
    name = name.rstrip(".").lower()
    label = label.lower()
    if name == f"{label}.local":
        return True
    for suffix in (f".{label}.local", f"-{label}.local"):
        if not name.endswith(suffix):
            continue
        prefix = name[: -len(suffix)]
        if prefix and "." not in prefix:
            return True
    return False


def wants_unicast(query: Query, source_port: int) -> bool:
    """QU 位或非 5353 来源（legacy unicast）走单播，其余标准 mDNS 查询走多播。"""
    return bool(query.qclass & CACHE_FLUSH) or source_port != MULTICAST_PORT


def _answer(
    data: bytes, label: str, ipv4: str, ipv6: str | None = None
) -> tuple[bytes, Query] | None:
    try:
        query = parse_query(data)
    except ValueError:
        return None
    if (query.qclass & CLASS_MASK) != CLASS_IN or not matches_name(query.name, label):
        return None
    if query.qtype not in (TYPE_A, TYPE_AAAA, TYPE_ANY):
        return None
    return build_response(query, ipv4, ipv6), query


def handle_packet(
    data: bytes, label: str, ipv4: str, ipv6: str | None = None
) -> bytes | None:
    result = _answer(data, label, ipv4, ipv6)
    return result[0] if result is not None else None


@dataclass
class WildcardResponder:
    label: str
    ipv4: str
    ipv6: str | None = None
    ipv6_enabled: bool = False

    def run(self) -> None:
        sock = _bind_multicast()
        sock.settimeout(30)
        print(
            "mDNS：通配应答 "
            f"{self.label}.local 与 *.{self.label}.local / *-{self.label}.local"
        )
        try:
            while True:
                try:
                    data, address = sock.recvfrom(9000)
                except TimeoutError:
                    if self.ipv6_enabled:
                        self.ipv6 = global_ipv6()
                    continue
                result = _answer(data, self.label, self.ipv4, self.ipv6)
                if result is None:
                    continue
                response, query = result
                if wants_unicast(query, address[1]):
                    sock.sendto(response, address)
                else:
                    _send_multicast(sock, response)
        finally:
            sock.close()


def _serve_wildcard(config: Config, ipv6: bool) -> None:
    address = lan_ipv4(config)
    if address is None:
        raise GatewayError("找不到 LAN IPv4 地址；在 machine.local.toml 设置 lan_ip")
    v6 = global_ipv6() if ipv6 else None
    if ipv6 and v6 is None:
        print("mDNS：没有全局 IPv6 前缀，AAAA 查询返回 NODATA")
    WildcardResponder(config.machine.label, address, v6, ipv6_enabled=ipv6).run()


def _serve_per_name(config: Config) -> None:
    dns_sd = shutil.which("dns-sd")
    if dns_sd is None:
        raise GatewayError("找不到 dns-sd；macOS 系统命令应位于 /usr/bin/dns-sd")
    processes: dict[str, subprocess.Popen[bytes]] = {}
    current: tuple[str, tuple[str, ...]] | None = None
    try:
        while True:
            address = lan_ipv4(config)
            if address is None:
                raise GatewayError(
                    "找不到 LAN IPv4 地址；在 machine.local.toml 设置 lan_ip"
                )
            names = read_names(config)
            desired = (address, names)
            if desired != current:
                _stop_all(processes)
                processes.clear()
                for name in names:
                    command = registration_command(
                        name, address, config.machine.http_port
                    )
                    processes[name] = subprocess.Popen(
                        command,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                current = desired
                print(f"mDNS：注册 {len(names)} 个名字，地址 {address}")
            else:
                for name, process in list(processes.items()):
                    if process.poll() is not None:
                        processes[name] = subprocess.Popen(
                            registration_command(
                                name, address, config.machine.http_port
                            ),
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                        )
            time.sleep(POLL_SECONDS)
    finally:
        _stop_all(processes)


def _stop_all(processes: dict[str, subprocess.Popen[bytes]]) -> None:
    for process in processes.values():
        process.terminate()
    for process in processes.values():
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()


def _with_sigterm(function: Callable[..., None], *args: object) -> None:
    def stop(signum: int, frame: object) -> None:
        raise KeyboardInterrupt

    previous = signal.signal(signal.SIGTERM, stop)
    try:
        function(*args)
    except KeyboardInterrupt:
        print("mDNS：已停止")
    finally:
        signal.signal(signal.SIGTERM, previous)


def _read_name(data: bytes, offset: int) -> tuple[str, int]:
    labels: list[str] = []
    visited: set[int] = set()
    end: int | None = None
    while True:
        if offset >= len(data):
            raise ValueError("DNS 名字越界")
        length = data[offset]
        if length & 0xC0 == 0xC0:
            if offset + 1 >= len(data):
                raise ValueError("DNS 指针不完整")
            pointer = ((length & 0x3F) << 8) | data[offset + 1]
            if end is None:
                end = offset + 2
            if pointer in visited:
                raise ValueError("DNS 指针循环")
            visited.add(pointer)
            offset = pointer
            continue
        if length == 0:
            if end is None:
                end = offset + 1
            break
        if length > 63:
            raise ValueError("DNS label 过长")
        start = offset + 1
        end_of_label = start + length
        if end_of_label > len(data):
            raise ValueError("DNS label 越界")
        try:
            label = data[start:end_of_label].decode("ascii")
        except UnicodeDecodeError as exc:
            raise ValueError("DNS label 不是 ASCII") from exc
        labels.append(label)
        offset = end_of_label
    if end is None:
        raise ValueError("DNS 名字缺少结束标记")
    return ".".join(labels), end


def _record(record_type: int, rdata: bytes) -> bytes:
    return (
        b"\xc0\x0c"
        + struct.pack(
            "!HHIH", record_type, CLASS_IN | CACHE_FLUSH, RECORD_TTL, len(rdata)
        )
        + rdata
    )


def _send_multicast(sock: socket.socket, data: bytes) -> None:
    """按接口逐次发送；多网卡时避免默认路由选错接口。"""
    addresses: list[str | None] = list(_interface_addresses()) or [None]
    sent = False
    for address in addresses:
        try:
            if address is not None:
                sock.setsockopt(
                    socket.IPPROTO_IP,
                    socket.IP_MULTICAST_IF,
                    socket.inet_aton(address),
                )
            sock.sendto(data, (MULTICAST_ADDRESS, MULTICAST_PORT))
            sent = True
        except OSError:
            continue
    if not sent:
        sock.sendto(data, (MULTICAST_ADDRESS, MULTICAST_PORT))


def _bind_multicast() -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if hasattr(socket, "SO_REUSEPORT"):
        with contextlib.suppress(OSError):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
    try:
        sock.bind(("", MULTICAST_PORT))
    except OSError as exc:
        sock.close()
        raise GatewayError(
            f"无法监听 UDP {MULTICAST_PORT}：{exc}；确认没有 Avahi 等进程占用"
        ) from exc

    group = socket.inet_aton(MULTICAST_ADDRESS)
    for address in [*_interface_addresses(), "0.0.0.0"]:
        membership = group + socket.inet_aton(address)
        with contextlib.suppress(OSError):
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, membership)
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
    return sock


def _interface_addresses() -> list[str]:
    if sys.platform == "win32":
        return []
    import fcntl

    addresses: list[str] = []
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        for _index, name in socket.if_nameindex():
            if name in ("lo", "lo0"):
                continue
            request = struct.pack("256s", name.encode("utf-8")[:15])
            try:
                result = fcntl.ioctl(probe.fileno(), 0x8915, request)
            except OSError:
                continue
            address = socket.inet_ntoa(result[20:24])
            if not address.startswith("127."):
                addresses.append(address)
    except OSError:
        pass
    finally:
        probe.close()
    return addresses
