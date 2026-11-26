"""端口分配与本机端口探测。

分配规则只在这里实现；调用方负责在 render 时把结果写回 ports.lock。
"""

from __future__ import annotations

import platform
import random
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .errors import GatewayError

ALLOCATION_FIRST = 8000
ALLOCATION_LAST = 9999
RESERVED_PORTS = frozenset({22})


@dataclass(frozen=True)
class SystemPorts:
    """运行机器上不应占用的端口。"""

    ephemeral: tuple[int, int] | None = None
    listening: frozenset[int] = frozenset()

    @classmethod
    def detect(cls) -> SystemPorts:
        return cls(
            ephemeral=_detect_ephemeral(),
            listening=frozenset(_detect_listening()),
        )


def parse_ephemeral(text: str) -> tuple[int, int] | None:
    parts = text.split()
    if len(parts) != 2:
        return None
    try:
        low, high = int(parts[0]), int(parts[1])
    except ValueError:
        return None
    if not 1 <= low <= high <= 65535:
        return None
    return low, high


def parse_proc_net_tcp(text: str) -> set[int]:
    ports: set[int] = set()
    for line in text.splitlines()[1:]:
        fields = line.split()
        if len(fields) < 4 or fields[3] != "0A":
            continue
        local = fields[1]
        if ":" not in local:
            continue
        try:
            ports.add(int(local.rsplit(":", 1)[1], 16))
        except ValueError:
            continue
    return ports


def parse_lsof_listen(text: str) -> set[int]:
    ports: set[int] = set()
    for line in text.splitlines():
        if not line.startswith("n") or ":" not in line:
            continue
        tail = line[1:].rsplit(":", 1)[1]
        if tail.isdigit():
            ports.add(int(tail))
    return ports


def sync_lock(
    lock: Mapping[str, int], service_ports: Mapping[str, int]
) -> dict[str, int]:
    """把解析后的 C 形态端口并入锁；保留已删除服务的条目。"""
    merged = dict(lock)
    merged.update(service_ports)
    return merged


def dump_lock(lock: Mapping[str, int]) -> str:
    lines = ["[ports]"]
    lines.extend(f"{slug} = {lock[slug]}" for slug in sorted(lock))
    return "\n".join(lines) + "\n"


def resolve_ports(
    declared: Mapping[str, int | None],
    lock: Mapping[str, int],
    *,
    http_port: int,
    https_port: int,
    allocate: bool,
    system: SystemPorts,
    rng: random.Random | None = None,
) -> tuple[dict[str, int], dict[str, int]]:
    """返回 (slug → C 形态端口, 更新后的锁文件内容)。

    allocate=False 时行为等同于 render --check：锁里缺条目就报错，不写盘。
    """
    reserved = set(RESERVED_PORTS) | {http_port, https_port}
    explicit = {slug: port for slug, port in declared.items() if port is not None}
    updated_lock = dict(lock)
    used = set(updated_lock.values()) | set(explicit.values()) | reserved
    used |= set(system.listening)

    picker = rng or random.SystemRandom()
    service_ports: dict[str, int] = {}

    for slug, explicit_port in declared.items():
        if explicit_port is not None:
            port = explicit_port
        elif slug in updated_lock:
            port = updated_lock[slug]
        elif allocate:
            port = _pick_port(used, system, picker)
            updated_lock[slug] = port
            used.add(port)
        else:
            raise GatewayError(
                f"services.d/{slug}.toml: port 未分配；"
                "运行 gateway render 生成 ports.lock 并提交"
            )
        service_ports[slug] = port

    for slug, port in service_ports.items():
        where = f"services.d/{slug}.toml"
        if port in reserved:
            raise GatewayError(
                f"{where}: C 形态端口 {port} 与 "
                "http_port/https_port/22 冲突，换一个端口"
            )
        ephemeral = system.ephemeral
        if ephemeral is not None and ephemeral[0] <= port <= ephemeral[1]:
            low, high = ephemeral
            raise GatewayError(
                f"{where}: C 形态端口 {port} 落在本机临时端口段 "
                f"{low}-{high}，换一个端口"
            )

    return service_ports, updated_lock


def _pick_port(used: set[int], system: SystemPorts, picker: random.Random) -> int:
    candidates = [
        port
        for port in range(ALLOCATION_FIRST, ALLOCATION_LAST + 1)
        if port not in used and not _in_ephemeral(port, system.ephemeral)
    ]
    if not candidates:
        raise GatewayError(
            f"ports.lock: {ALLOCATION_FIRST}–{ALLOCATION_LAST} 无可用端口；"
            "释放占用或给服务显式指定 port"
        )
    return picker.choice(candidates)


def _in_ephemeral(port: int, ephemeral: tuple[int, int] | None) -> bool:
    return ephemeral is not None and ephemeral[0] <= port <= ephemeral[1]


def _detect_ephemeral() -> tuple[int, int] | None:
    try:
        text = Path("/proc/sys/net/ipv4/ip_local_port_range").read_text(
            encoding="utf-8"
        )
    except OSError:
        text = ""
    if text:
        return parse_ephemeral(text)
    if platform.system() == "Darwin":
        try:
            proc = subprocess.run(
                [
                    "sysctl",
                    "-n",
                    "net.inet.ip.portrange.first",
                    "net.inet.ip.portrange.last",
                ],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if proc.returncode == 0:
            return parse_ephemeral(proc.stdout)
    return None


def _detect_listening() -> set[int]:
    system = platform.system()
    if system == "Linux":
        ports: set[int] = set()
        for name in ("/proc/net/tcp", "/proc/net/tcp6"):
            try:
                text = Path(name).read_text(encoding="utf-8")
            except OSError:
                continue
            ports |= parse_proc_net_tcp(text)
        return ports
    if system == "Darwin":
        try:
            proc = subprocess.run(
                ["lsof", "-nP", "-iTCP", "-sTCP:LISTEN", "-Fn"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return set()
        if proc.returncode == 0:
            return parse_lsof_listen(proc.stdout)
    return set()
