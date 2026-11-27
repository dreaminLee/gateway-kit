"""mDNS 名字清单、发布模式与应答器（pytest）。"""

import os
import socket
import struct
import subprocess

import pytest

from gateway_kit.cli import main
from gateway_kit.errors import GatewayError
from gateway_kit.mdns import (
    Query,
    build_query,
    build_response,
    effective_mode,
    handle_packet,
    lan_ipv4,
    matches_name,
    parse_query,
    read_names,
    registration_command,
    response_ipv4,
    serve,
    wants_unicast,
)
from gateway_kit.paths import KIT_ROOT
from gateway_kit.render.common import build_plan, render_config
from gateway_kit.render.mdns import render_mdns_names
from tests.helpers import (
    SYSTEM,
    load,
    local_toml,
    machine_toml,
    service_toml,
)


def _query(name: str, qtype: int = 1, flags: int = 0, qclass: int = 1) -> bytes:
    labels = b""
    for part in name.rstrip(".").split("."):
        labels += bytes([len(part)]) + part.encode("ascii")
    return (
        struct.pack("!HHHHHH", 0x1234, flags, 1, 0, 0, 0)
        + labels
        + b"\x00"
        + struct.pack("!HH", qtype, qclass)
    )


def _counts(data: bytes) -> tuple[int, int]:
    _identifier, _flags, questions, answers, _ns, _ar = struct.unpack(
        "!HHHHHH", data[:12]
    )
    return questions, answers


def test_names_include_label_and_enabled_services(host):
    config = load(
        host(
            services={
                "app": service_toml("app", port=8088),
                "hidden": service_toml("hidden", port=8089, nav=False),
                "off": service_toml("off", port=8090, enabled=False),
            }
        )
    )
    assert render_mdns_names(config).splitlines() == [
        "demo-host.local",
        "app.demo-host.local",
        "app-demo-host.local",
        "hidden.demo-host.local",
        "hidden-demo-host.local",
    ]


def test_names_include_nav_hosts(host):
    config = load(
        host(
            machine=machine_toml(nav={"hosts": ["gateway"]}),
            services={"app": service_toml("app", port=8088)},
        )
    )
    assert render_mdns_names(config).splitlines() == [
        "demo-host.local",
        "gateway.demo-host.local",
        "gateway-demo-host.local",
        "app.demo-host.local",
        "app-demo-host.local",
    ]


def test_build_plan_includes_names(host):
    config = load(host(services={"app": service_toml("app", port=8088)}))
    plan = build_plan(
        config, version="1.2.3", commit="abc", updated={"app": "2026-01-01"}
    )
    assert "mdns/names.txt" in plan
    assert "app.demo-host.local" in plan["mdns/names.txt"].text


@pytest.mark.parametrize(
    ("requested", "system", "expected"),
    [
        ("auto", "Darwin", "per-name"),
        ("auto", "Linux", "wildcard"),
        ("auto", "Windows", "wildcard"),
        ("off", "Darwin", "off"),
        ("per-name", "Darwin", "per-name"),
        ("wildcard", "Linux", "wildcard"),
    ],
)
def test_effective_mode(requested, system, expected):
    assert effective_mode(requested, system) == expected


def test_registration_command():
    assert registration_command("app.demo-host.local", "192.0.2.10", 80) == [
        "dns-sd",
        "-P",
        "app.demo-host",
        "_gateway-kit._tcp",
        "local",
        "80",
        "app.demo-host.local",
        "192.0.2.10",
    ]


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("demo-host.local", True),
        ("app.demo-host.local", True),
        ("app-demo-host.local", True),
        ("foo-bar.demo-host.local", True),
        ("APP.DEMO-HOST.LOCAL.", True),
        ("nested.app.demo-host.local", False),
        ("app.demo-host.local.evil", False),
        ("other.local", False),
        ("-demo-host.local", False),
    ],
)
def test_matches_name(name, expected):
    assert matches_name(name, "demo-host") is expected


def test_parse_query():
    query = parse_query(_query("app.demo-host.local", 28))
    assert isinstance(query, Query)
    assert query.identifier == 0x1234
    assert query.name == "app.demo-host.local"
    assert query.qtype == 28
    assert query.qclass == 1


def test_build_query_round_trip():
    query = parse_query(build_query("app.demo-host.local", 28))
    assert query.name == "app.demo-host.local"
    assert query.qtype == 28


def test_response_ipv4_extracts_addresses():
    response = build_response(parse_query(_query("app.demo-host.local")), "192.0.2.10")
    assert response_ipv4(response) == ("192.0.2.10",)


def test_response_has_a_record():
    response = build_response(parse_query(_query("app.demo-host.local")), "192.0.2.10")
    questions, answers = _counts(response)
    assert questions == 1
    assert answers == 1
    assert socket.inet_aton("192.0.2.10") in response


def test_aaaa_without_prefix_is_nodata():
    response = build_response(
        parse_query(_query("app.demo-host.local", 28)), "192.0.2.10"
    )
    questions, answers = _counts(response)
    assert questions == 1
    assert answers == 0


def test_aaaa_with_global_prefix():
    response = build_response(
        parse_query(_query("app.demo-host.local", 28)),
        "192.0.2.10",
        "2001:db8::1",
    )
    _questions, answers = _counts(response)
    assert answers == 1
    assert socket.inet_pton(socket.AF_INET6, "2001:db8::1") in response


def test_any_query_returns_both_families():
    response = build_response(
        parse_query(_query("app.demo-host.local", 255)),
        "192.0.2.10",
        "2001:db8::1",
    )
    _questions, answers = _counts(response)
    assert answers == 2


def test_qu_query_is_accepted_and_normalized():
    query = _query("app.demo-host.local", qclass=0x8001)
    response = handle_packet(query, "demo-host", "192.0.2.10")
    assert response is not None
    assert response_ipv4(response) == ("192.0.2.10",)

    offset = 12
    while response[offset]:
        offset += 1 + response[offset]
    offset += 1
    _qtype, qclass = struct.unpack("!HH", response[offset : offset + 4])
    assert qclass == 1


def test_wants_unicast():
    standard = parse_query(_query("app.demo-host.local"))
    qu = parse_query(_query("app.demo-host.local", qclass=0x8001))
    assert wants_unicast(standard, 5353) is False
    assert wants_unicast(qu, 5353) is True
    assert wants_unicast(standard, 49152) is True


def test_handle_packet_filters():
    query = _query("app.demo-host.local")
    assert handle_packet(query, "demo-host", "192.0.2.10") is not None
    assert handle_packet(query, "other-host", "192.0.2.10") is None
    assert (
        handle_packet(_query("demo-host.local", 16), "demo-host", "192.0.2.10") is None
    )
    assert (
        handle_packet(
            _query("demo-host.local", flags=0x8000), "demo-host", "192.0.2.10"
        )
        is None
    )


def test_invalid_query_is_ignored():
    malformed = (
        struct.pack("!HHHHHH", 1, 0, 1, 0, 0, 0)
        + b"\x01\xff\x00"
        + struct.pack("!HH", 1, 1)
    )
    assert handle_packet(malformed, "demo-host", "192.0.2.10") is None
    with pytest.raises(ValueError):
        parse_query(malformed)


def test_lan_ip_uses_config(host):
    config = load(host(local=local_toml(lan_ip="192.0.2.10")))
    assert lan_ipv4(config) == "192.0.2.10"


def test_serve_off(host, capsys):
    config = load(host(machine=machine_toml(mdns="off")))
    serve(config, system="Darwin")
    assert "已关闭" in capsys.readouterr().out


def test_per_name_rejected_outside_macos(host):
    config = load(host(machine=machine_toml(mdns="per-name")))
    with pytest.raises(GatewayError, match="per-name"):
        serve(config, system="Linux")


def test_wildcard_rejected_on_macos(host):
    config = load(host(machine=machine_toml(mdns="wildcard")))
    with pytest.raises(GatewayError, match="wildcard"):
        serve(config, system="Darwin")


def test_read_names_requires_rendered_file(host):
    config = load(host())
    with pytest.raises(GatewayError, match=r"names\.txt"):
        read_names(config)


def test_read_names_after_render(host):
    root = host(
        machine=machine_toml(mdns="off"),
        services={"app": service_toml("app", port=8088)},
    )
    render_config(root, check=False, version="1.2.3", commit="abc", system=SYSTEM)
    config = load(root)
    assert read_names(config) == (
        "demo-host.local",
        "app.demo-host.local",
        "app-demo-host.local",
    )


def test_cli_mdns_serve_off(host, capsys):
    root = host(machine=machine_toml(mdns="off"))
    code = main(["--config-dir", str(root), "mdns", "serve"])
    assert code == 0
    assert "已关闭" in capsys.readouterr().out


def test_install_scripts_parse():
    for name in ("install-mdns-macos.sh", "install-mdns-linux.sh"):
        result = subprocess.run(
            ["bash", "-n", str(KIT_ROOT / "scripts" / name)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr


def test_install_mdns_linux_continues_when_linger_fails(tmp_path):
    host = tmp_path / "host"
    (host / "gateway").mkdir(parents=True)
    (host / "gateway" / "gateway").write_text("#!/bin/sh\n", encoding="utf-8")
    (host / "gateway" / "machine.toml").write_text("schema = 1\n", encoding="utf-8")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls.log"
    for name, body in {
        "loginctl": 'echo "loginctl $@" >> "$CALL_LOG"\nexit 1\n',
        "systemctl": 'echo "systemctl $@" >> "$CALL_LOG"\nexit 0\n',
    }.items():
        path = bin_dir / name
        path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        path.chmod(0o755)

    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}:{env['PATH']}",
            "CALL_LOG": str(log),
            "XDG_CONFIG_HOME": str(tmp_path / "config"),
            "HOME": str(tmp_path / "home"),
            "USER": "tester",
        }
    )
    result = subprocess.run(
        ["bash", str(KIT_ROOT / "scripts" / "install-mdns-linux.sh"), str(host)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "警告" in result.stderr
    unit = tmp_path / "config" / "systemd" / "user" / "gateway-kit-mdns.service"
    assert unit.is_file()
    calls = log.read_text(encoding="utf-8")
    assert "loginctl enable-linger tester" in calls
    assert "systemctl --user enable --now gateway-kit-mdns.service" in calls


def test_unit_templates_have_placeholders():
    service = (KIT_ROOT / "assets" / "units" / "gateway-kit-mdns.service").read_text(
        encoding="utf-8"
    )
    plist = (KIT_ROOT / "assets" / "units" / "io.gateway-kit.mdns.plist").read_text(
        encoding="utf-8"
    )
    assert "@GATEWAY_WRAPPER@" in service
    assert "@GATEWAY_WRAPPER@" in plist
    assert "@LOG_PATH@" in plist
    assert "mdns serve" in service
    assert "<string>mdns</string>" in plist
