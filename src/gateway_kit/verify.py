"""入口探测：本地回环、指定目标与远端观测。"""

from __future__ import annotations

import ipaddress
import platform
import re
import shlex
import shutil
import socket
import ssl
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.error import HTTPError, URLError
from urllib.request import HTTPSHandler, ProxyHandler, Request, build_opener

from .errors import GatewayError
from .mdns import build_query, read_names, response_ipv4
from .render.urls import https_url

if TYPE_CHECKING:
    from .config import Config, Service

HTTP_TIMEOUT = 3
TCP_TIMEOUT = 2
MDNS_TIMEOUT = 2
# 内部 CA 的证书链无法校验，verify 只判可达
_UNVERIFIED = ssl.create_default_context()
_UNVERIFIED.check_hostname = False
_UNVERIFIED.verify_mode = ssl.CERT_NONE
_OPENER = build_opener(ProxyHandler({}), HTTPSHandler(context=_UNVERIFIED))
_IPV4 = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")


@dataclass(frozen=True)
class Row:
    observation: str
    check: str
    target: str
    result: str
    ok: bool | None


@dataclass(frozen=True)
class VerifyResult:
    rows: tuple[Row, ...]

    @property
    def failed(self) -> bool:
        return any(row.ok is False for row in self.rows)


def run_verify(
    config: Config,
    *,
    target: str | None = None,
    external: str | None = None,
    system: str | None = None,
) -> VerifyResult:
    if target is not None and external is not None:
        raise GatewayError("--target 与 --external 不能同时使用")
    ca = _fetch_ca(config) if config.machine.tls == "internal" else None
    try:
        rows = _local_rows(config, system or platform.system(), ca=ca)
        if target is not None:
            _validate_target(target)
            rows.extend(_target_rows(config, target, ca=ca))
    finally:
        if ca is not None:
            shutil.rmtree(ca.parent, ignore_errors=True)
    if external is not None:
        try:
            rows.extend(_external_rows(config, external))
        except GatewayError as exc:
            rows.append(Row(f"观测机 {external}", "external", "-", str(exc), False))
    rows.extend(_mdns_rows(config, system or platform.system()))
    return VerifyResult(tuple(rows))


def render_table(result: VerifyResult) -> str:
    headers = ("观测点", "检查", "目标", "结果", "判定")
    body = [
        (
            row.observation,
            row.check,
            row.target,
            row.result,
            _verdict(row.ok),
        )
        for row in result.rows
    ]
    widths = [
        max(len(headers[index]), *(len(line[index]) for line in body))
        for index in range(len(headers))
    ]
    lines = [
        " | ".join(
            headers[index].ljust(widths[index]) for index in range(len(headers))
        ),
        "-+-".join("-" * width for width in widths),
    ]
    for line in body:
        lines.append(
            " | ".join(
                line[index].ljust(widths[index]) for index in range(len(headers))
            )
        )
    return "\n".join(lines) + "\n"


def write_report(config: Config, result: VerifyResult) -> str:
    path = config.config_dir / "generated" / "report.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    verdict = "失败" if result.failed else "通过"
    text = f"# gateway-kit verify {stamp}\n\n{render_table(result)}\n结论：{verdict}\n"
    path.write_text(text, encoding="utf-8")
    return str(path)


def _local_rows(config: Config, system: str, ca: Path | None = None) -> list[Row]:
    machine = config.machine
    observation = "本机回环"
    rows: list[Row] = []
    if machine.lan_ip is not None:
        rows.append(
            _http_row(
                observation,
                "health lan",
                _http_url(machine.lan_ip, machine.http_port, "/health"),
            )
        )
    else:
        rows.append(Row(observation, "health lan", "-", "未配置 lan_ip", None))
    if machine.mdns == "off":
        rows.append(Row(observation, "health label", "-", "mDNS off", None))
    else:
        label = f"{machine.label}.local"
        label_url = _http_url(label, machine.http_port, "/health")
        row = _http_row(observation, "health label", label_url)
        if not row.ok and row.result == "DNS 解析失败":
            addresses = _resolve_mdns(label, config, system)
            if addresses:
                for address in addresses:
                    retry = _http_row(
                        observation,
                        "health label",
                        label_url,
                        host=label,
                        connect_url=_http_url(address, machine.http_port, "/health"),
                        via=address,
                    )
                    row = retry
                    if retry.ok:
                        break
            else:
                row = Row(
                    observation,
                    "health label",
                    label_url,
                    "DNS 解析失败；mDNS 未解析",
                    False,
                )
        rows.append(row)
    rows.extend(_service_rows(config, observation, "127.0.0.1", ca=ca))
    return rows


def _target_rows(config: Config, target: str, ca: Path | None = None) -> list[Row]:
    machine = config.machine
    observation = f"目标 {target}"
    rows = [
        _http_row(
            observation,
            "health",
            _http_url(target, machine.http_port, "/health"),
        )
    ]
    rows.extend(_service_rows(config, observation, target, ca=ca))
    return rows


def _service_rows(
    config: Config, observation: str, base: str, ca: Path | None = None
) -> list[Row]:
    machine = config.machine
    rows: list[Row] = []
    internal = machine.tls == "internal"
    for service in config.services:
        if not service.enabled:
            continue
        gated = service.auth != "none"
        name_a = f"{service.slug}.{machine.label}.local"
        name_b = f"{service.slug}-{machine.label}.local"
        if internal:
            rows.append(
                _http_row(
                    observation,
                    f"A {service.slug}",
                    https_url(name_a, machine.https_port),
                    resolve=f"{name_a}:{machine.https_port}:{base}",
                    ca=ca,
                    expect_login=gated,
                )
            )
            rows.append(
                _http_row(
                    observation,
                    f"B {service.slug}",
                    https_url(name_b, machine.https_port),
                    resolve=f"{name_b}:{machine.https_port}:{base}",
                    ca=ca,
                    expect_login=gated,
                )
            )
            rows.append(
                _http_row(
                    observation,
                    f"C {service.slug}",
                    https_url(
                        machine.lan_ip or base,
                        config.service_ports[service.slug],
                    ),
                    ca=ca,
                    expect_login=gated,
                )
            )
        else:
            rows.append(
                _http_row(
                    observation,
                    f"A {service.slug}",
                    _http_url(base, machine.http_port, "/"),
                    host=name_a,
                )
            )
            rows.append(
                _http_row(
                    observation,
                    f"B {service.slug}",
                    _http_url(base, machine.http_port, "/"),
                    host=name_b,
                )
            )
            rows.append(
                _http_row(
                    observation,
                    f"C {service.slug}",
                    _http_url(base, config.service_ports[service.slug], "/"),
                )
            )
        rows.extend(_l4_rows(observation, service, base))
    return rows


def _l4_rows(observation: str, service: Service, base: str) -> list[Row]:
    rows: list[Row] = []
    for entry in service.l4:
        span = (
            str(entry.port)
            if entry.port_end is None
            else f"{entry.port}-{entry.port_end}"
        )
        target = f"{_url_host(base)}:{span}/{entry.proto}"
        check = f"l4 {service.slug} {span}"
        if entry.proto != "tcp":
            rows.append(Row(observation, check, target, "UDP 跳过", None))
            continue
        last = entry.port_end if entry.port_end is not None else entry.port
        failures: list[str] = []
        for port in range(entry.port, last + 1):
            ok, text = _tcp_status(base, port)
            if not ok:
                failures.append(f"{port} {text}")
        if failures:
            rows.append(Row(observation, check, target, failures[0], False))
        else:
            rows.append(
                Row(
                    observation,
                    check,
                    target,
                    f"{last - entry.port + 1} 个端口可达",
                    True,
                )
            )
    return rows


def _mdns_rows(config: Config, system: str) -> list[Row]:
    machine = config.machine
    if machine.mdns == "off":
        return [Row("本机 mDNS", "mdns", "-", "关闭", None)]
    try:
        names = read_names(config)
    except GatewayError as exc:
        return [Row("本机 mDNS", "mdns", "-", str(exc), False)]
    rows: list[Row] = []
    for name in names:
        addresses = _resolve_mdns(name, config, system)
        expected = machine.lan_ip
        if not addresses:
            rows.append(Row("本机 mDNS", f"mdns {name}", name, "未解析", False))
            continue
        matched = expected is None or expected in addresses
        result = ", ".join(addresses)
        if not matched:
            result = f"{result}（期望 {expected}）"
        rows.append(Row("本机 mDNS", f"mdns {name}", name, result, matched))
    return rows


def _resolve_mdns(name: str, config: Config, system: str) -> tuple[str, ...]:
    if system == "Darwin":
        return _dns_sd_lookup(name)
    address = config.machine.lan_ip
    if address is None:
        return ()
    return _unicast_mdns(name, address)


def _dns_sd_lookup(name: str) -> tuple[str, ...]:
    try:
        process = subprocess.Popen(
            ["dns-sd", "-G", "v4", name],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
    except OSError:
        return ()
    try:
        output, _ = process.communicate(timeout=MDNS_TIMEOUT)
    except subprocess.TimeoutExpired:
        process.kill()
        output, _ = process.communicate()
    addresses: list[str] = []
    for candidate in _IPV4.findall(output):
        try:
            parsed = ipaddress.IPv4Address(candidate)
        except ValueError:
            continue
        text = str(parsed)
        if text not in addresses:
            addresses.append(text)
    return tuple(addresses)


def _unicast_mdns(name: str, server: str) -> tuple[str, ...]:
    sock: socket.socket | None = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(MDNS_TIMEOUT)
        sock.sendto(build_query(name), (server, 5353))
        data, _ = sock.recvfrom(4096)
    except OSError:
        return ()
    finally:
        if sock is not None:
            sock.close()
    return response_ipv4(data)


def _http_row(
    observation: str,
    check: str,
    url: str,
    *,
    host: str | None = None,
    connect_url: str | None = None,
    via: str | None = None,
    resolve: str | None = None,
    ca: Path | None = None,
    expect_login: bool = False,
) -> Row:
    if resolve is not None or ca is not None:
        status, error = _curl_status(connect_url or url, resolve=resolve, ca=ca)
    else:
        status, error = _http_status(connect_url or url, host)
    if error is not None:
        result = error
        ok = False
    elif status is None:
        result = "无响应"
        ok = False
    elif 200 <= status < 300:
        result = str(status)
        ok = True
    elif status == 404:
        result = "404 Host 未声明"
        ok = False
    elif status == 502:
        result = "502 上游未启动"
        ok = False
    elif status in (401, 407) and expect_login:
        result = f"{status} 需要登录"
        ok = True
    elif status in (302, 307) and expect_login:
        result = "跳转登录"
        ok = True
    else:
        result = f"HTTP {status}"
        ok = False
    if via is not None:
        result = f"{result}（via {via}）"
    return Row(observation, check, url, result, ok)


def _fetch_ca(config: Config) -> Path | None:
    """把导航页站点的 /ca.crt 取到临时文件，供 curl 校验证书链。"""
    host = config.machine.lan_ip
    if host is None:
        return None
    url = _http_url(host, config.machine.http_port, "/ca.crt")
    directory = Path(tempfile.mkdtemp(prefix="gateway-kit-ca-"))
    path = directory / "ca.crt"
    try:
        with _OPENER.open(url, timeout=HTTP_TIMEOUT) as response:
            path.write_bytes(response.read())
    except (URLError, OSError, TimeoutError):
        shutil.rmtree(directory, ignore_errors=True)
        return None
    return path


def _curl_status(
    url: str,
    *,
    resolve: str | None = None,
    ca: Path | None = None,
) -> tuple[int | None, str | None]:
    command = [
        "curl",
        "-sS",
        "-o",
        "/dev/null",
        "-w",
        "%{http_code}",
        "--max-time",
        str(HTTP_TIMEOUT),
    ]
    if resolve is not None:
        command.extend(["--resolve", resolve])
    if ca is not None:
        command.extend(["--cacert", str(ca)])
    else:
        command.append("-k")
    command.append(url)
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=HTTP_TIMEOUT + 2,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return None, f"curl 失败：{exc}"
    code = completed.stdout.strip()
    if completed.returncode != 0 or not code.isdigit():
        detail = completed.stderr.strip().splitlines()
        return None, detail[-1] if detail else f"curl 退出码 {completed.returncode}"
    return int(code), None


def _http_status(url: str, host: str | None = None) -> tuple[int | None, str | None]:
    headers = {"Host": host} if host is not None else {}
    request = Request(url, headers=headers)
    try:
        with _OPENER.open(request, timeout=HTTP_TIMEOUT) as response:
            return response.status, None
    except HTTPError as exc:
        return exc.code, None
    except (URLError, TimeoutError, OSError) as exc:
        return None, _error_text(getattr(exc, "reason", exc))


def _tcp_status(host: str, port: int) -> tuple[bool, str]:
    try:
        connection = socket.create_connection(
            (_socket_host(host), port), timeout=TCP_TIMEOUT
        )
    except ConnectionRefusedError:
        return False, "连接拒绝"
    except TimeoutError:
        return False, "超时"
    except OSError as exc:
        return False, str(exc) or "连接失败"
    connection.close()
    return True, "开放"


def _external_rows(config: Config, ssh_host: str) -> list[Row]:
    target = config.machine.lan_ip
    if target is None:
        raise GatewayError("--external 需要 machine.local.toml 的 lan_ip")
    script = _external_script(config, target)
    try:
        completed = subprocess.run(
            ["ssh", "-o", "ConnectTimeout=5", ssh_host, "bash", "-s"],
            input=script,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise GatewayError(f"ssh {ssh_host} 失败：{exc}") from exc
    if completed.returncode != 0:
        detail = completed.stderr.strip().splitlines()
        message = detail[-1] if detail else f"退出码 {completed.returncode}"
        raise GatewayError(f"ssh {ssh_host} 失败：{message}")

    values: dict[str, str] = {}
    for line in completed.stdout.splitlines():
        key, separator, value = line.partition("\t")
        if separator:
            values[key.strip()] = value.strip()

    observation = f"观测机 {ssh_host}"
    machine = config.machine
    internal = machine.tls == "internal"
    rows = [
        _external_http_row(
            observation,
            "health",
            _http_url(target, machine.http_port, "/health"),
            values.get("health"),
        )
    ]
    for service in config.services:
        if not service.enabled:
            continue
        rows.append(
            _external_http_row(
                observation,
                f"A {service.slug}",
                https_url(f"{service.slug}.{machine.label}.local", machine.https_port)
                if internal
                else _http_url(target, machine.http_port, "/"),
                values.get(f"a:{service.slug}"),
            )
        )
        rows.append(
            _external_http_row(
                observation,
                f"B {service.slug}",
                https_url(f"{service.slug}-{machine.label}.local", machine.https_port)
                if internal
                else _http_url(target, machine.http_port, "/"),
                values.get(f"b:{service.slug}"),
            )
        )
        rows.append(
            _external_http_row(
                observation,
                f"C {service.slug}",
                https_url(target, config.service_ports[service.slug])
                if internal
                else _http_url(target, config.service_ports[service.slug], "/"),
                values.get(f"c:{service.slug}"),
            )
        )
        for entry in service.l4:
            span = (
                str(entry.port)
                if entry.port_end is None
                else f"{entry.port}-{entry.port_end}"
            )
            check = f"l4 {service.slug} {span}"
            l4_target = f"{_url_host(target)}:{span}/{entry.proto}"
            if entry.proto != "tcp":
                rows.append(Row(observation, check, l4_target, "UDP 跳过", None))
                continue
            last = entry.port_end if entry.port_end is not None else entry.port
            failures = [
                port
                for port in range(entry.port, last + 1)
                if values.get(f"l4:{service.slug}:{port}") != "open"
            ]
            if failures:
                rows.append(
                    Row(
                        observation,
                        check,
                        l4_target,
                        f"端口 {failures[0]} 不可达",
                        False,
                    )
                )
            else:
                rows.append(
                    Row(
                        observation,
                        check,
                        l4_target,
                        f"{last - entry.port + 1} 个端口可达",
                        True,
                    )
                )
    return rows


def _external_http_row(
    observation: str, check: str, url: str, value: str | None
) -> Row:
    if value is None:
        return Row(observation, check, url, "未返回结果", False)
    if value == "ERR" or value == "000":
        return Row(observation, check, url, "请求失败", False)
    try:
        status = int(value)
    except ValueError:
        return Row(observation, check, url, value, False)
    if 200 <= status < 300:
        return Row(observation, check, url, str(status), True)
    if status == 404:
        return Row(observation, check, url, "404 Host 未声明", False)
    if status == 502:
        return Row(observation, check, url, "502 上游未启动", False)
    return Row(observation, check, url, f"HTTP {status}", False)


def _external_script(config: Config, target: str) -> str:
    machine = config.machine
    internal = machine.tls == "internal"
    lines = [
        "set -u",
        f"target={shlex.quote(target)}",
        f"http_port={machine.http_port}",
        f"https_port={machine.https_port}",
        # 内部 CA 在观测机上没有信任，探测只判可达，统一跳过证书校验
        "http() { curl -sS -o /dev/null -w '%{http_code}' --max-time 3"
        ' "http://$target:$http_port$1" 2>/dev/null || echo ERR; }',
    ]
    if internal:
        lines.extend(
            [
                "named() { curl -k -sS -o /dev/null -w '%{http_code}' --max-time 3"
                ' --resolve "$2:$https_port:$target"'
                ' "https://$2:$https_port/" 2>/dev/null || echo ERR; }',
                "direct() { curl -k -sS -o /dev/null -w '%{http_code}' --max-time 3"
                ' "https://$target:$1/" 2>/dev/null || echo ERR; }',
            ]
        )
    else:
        lines.extend(
            [
                "named() { curl -sS -o /dev/null -w '%{http_code}' --max-time 3"
                ' -H "Host: $2" "http://$target:$http_port/" 2>/dev/null'
                " || echo ERR; }",
                "direct() { curl -sS -o /dev/null -w '%{http_code}' --max-time 3"
                ' "http://$target:$1/" 2>/dev/null || echo ERR; }',
            ]
        )
    lines.extend(
        [
            'tcp() { (exec 3<>"/dev/tcp/$target/$1") 2>/dev/null'
            " && echo open || echo closed; }",
            "printf 'health\\t%s\\n' \"$(http /health)\"",
        ]
    )
    for service in config.services:
        if not service.enabled:
            continue
        lines.append(
            f"printf 'a:{service.slug}\\t%s\\n' "
            f'"$(named / {service.slug}.{machine.label}.local)"'
        )
        lines.append(
            f"printf 'b:{service.slug}\\t%s\\n' "
            f'"$(named / {service.slug}-{machine.label}.local)"'
        )
        lines.append(
            f"printf 'c:{service.slug}\\t%s\\n' "
            f'"$(direct {config.service_ports[service.slug]})"'
        )
        for entry in service.l4:
            if entry.proto != "tcp":
                continue
            last = entry.port_end if entry.port_end is not None else entry.port
            for port in range(entry.port, last + 1):
                lines.append(
                    f"printf 'l4:{service.slug}:{port}\\t%s\\n' \"$(tcp {port})\""
                )
    return "\n".join(lines) + "\n"


def _validate_target(target: str) -> None:
    try:
        ipaddress.ip_address(target)
    except ValueError as exc:
        raise GatewayError(f"--target 不是 IP 地址：{target}") from exc


def _http_url(host: str, port: int, path: str) -> str:
    suffix = "" if port == 80 else f":{port}"
    return f"http://{_url_host(host)}{suffix}{path}"


def _socket_host(host: str) -> str:
    if host.startswith("[") and host.endswith("]"):
        return host[1:-1]
    return host


def _url_host(host: str) -> str:
    if ":" in host and not host.startswith("["):
        return f"[{host}]"
    return host


def _error_text(reason: object) -> str:
    if isinstance(reason, ConnectionRefusedError):
        return "连接拒绝"
    if isinstance(reason, TimeoutError):
        return "超时"
    if isinstance(reason, socket.gaierror):
        return "DNS 解析失败"
    text = str(reason).strip()
    return text or "网络错误"


def _verdict(ok: bool | None) -> str:
    if ok is None:
        return "跳过"
    return "通过" if ok else "失败"
