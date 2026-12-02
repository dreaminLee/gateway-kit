"""配置加载与字段校验（pytest）。"""

import pytest

from gateway_kit.config import label_from_hostname
from gateway_kit.errors import GatewayError
from gateway_kit.paths import KIT_ROOT
from tests.functional.helpers import expect_error
from tests.helpers import (
    load,
    local_toml,
    machine_toml,
    service_toml,
)


def test_loads_full_manifest(host):
    services = {
        "gitea": service_toml(
            "gitea",
            port=8088,
            l4=[{"port": 2222, "proto": "tcp", "to": "gitea:22"}],
        ),
        "turn": service_toml(
            "turn",
            upstream="coturn:3478",
            l4=[
                {
                    "port": 52000,
                    "port_end": 52100,
                    "proto": "udp",
                    "to": "coturn",
                }
            ],
        ),
        "coturn": service_toml(
            "coturn",
            port=8090,
            upstream="coturn:3478",
            direct_ports=[
                {"port": 6881, "proto": "tcp"},
                {"port": 6881, "proto": "udp"},
            ],
        ),
        "app": service_toml(
            "app",
            port=8091,
            root="web",
            api=["/sessions", "/events"],
            rewrite_host="127.0.0.1:6806",
        ),
    }
    root = host(
        machine=machine_toml(l4_engine="nginx", mdns="per-name"),
        local=local_toml(
            vpn_ip="192.0.2.11",
            hosts={"jellyfin-host": "192.0.2.10"},
        ),
        services=services,
        lock={"turn": 8089, "retired": 8092},
    )
    config = load(root)

    assert config.schema == 1
    assert config.machine.label == "demo-host"
    assert config.machine.l4_engine == "nginx"
    assert config.machine.lan_ip == "192.0.2.10"
    assert config.machine.vpn_ip == "192.0.2.11"
    assert config.machine.hosts["jellyfin-host"] == "192.0.2.10"
    assert config.machine.l4_allow is not None
    assert config.nav.title == "demo-host 服务"

    by_slug = {service.slug: service for service in config.services}
    assert config.service_ports == {
        "app": 8091,
        "coturn": 8090,
        "gitea": 8088,
        "turn": 8089,
    }
    assert config.ports["retired"] == 8092
    assert by_slug["turn"].l4[0].port_end == 52100
    assert by_slug["coturn"].direct_ports[1].proto == "udp"
    assert by_slug["app"].root == (root / "web").resolve()
    assert by_slug["app"].api == ("/sessions", "/events")
    assert by_slug["app"].rewrite_host == "127.0.0.1:6806"
    assert by_slug["gitea"].l4[0].to == "gitea:22"


def test_missing_local_file_is_allowed(host):
    config = load(
        host(
            local=None,
            services={"gitea": service_toml("gitea", port=8088)},
        )
    )
    assert config.machine.lan_ip is None
    assert config.machine.l4_allow is None


def test_missing_l4_allow_section_is_allowed(host):
    config = load(
        host(
            local=local_toml(l4_allow=None),
            services={"gitea": service_toml("gitea", port=8088)},
        )
    )
    assert config.machine.l4_allow is None


def test_disabled_service_is_kept(host):
    config = load(
        host(services={"gitea": service_toml("gitea", port=8088, enabled=False)})
    )
    assert config.services[0].enabled is False


def test_name_defaults_to_slug(host):
    data = service_toml("gitea", port=8088)
    del data["service"]["name"]
    config = load(host(services={"gitea": data}))
    assert config.services[0].name == "gitea"


def test_empty_services_dir(host):
    assert load(host()).services == ()


def test_repository_fixture_loads():
    root = KIT_ROOT / "tests" / "fixtures" / "host-valid"
    config = load(root)

    assert config.machine.label == "demo-host"
    assert {service.slug for service in config.services} == {
        "app",
        "coturn",
        "gitea",
        "hidden",
        "turn",
    }
    assert config.service_ports["turn"] == 8089
    assert config.ports["retired"] == 8093
    assert {service.slug for service in config.services if service.enabled} == {
        "app",
        "coturn",
        "gitea",
        "turn",
    }
    hidden = next(service for service in config.services if service.slug == "hidden")
    assert hidden.nav is False
    assert hidden.enabled is False


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("My Mac.local", "my-mac-local"),
        ("A" * 80, "a" * 63),
    ],
)
def test_label_from_hostname(value, expected):
    assert label_from_hostname(value) == expected


@pytest.mark.parametrize("value", ["", "---", "macbook@"])
def test_label_from_hostname_rejects_invalid(value):
    with pytest.raises(GatewayError):
        label_from_hostname(value)


def _machine_without_schema():
    data = machine_toml()
    del data["schema"]
    return data


def _machine_with_extra():
    data = machine_toml()
    data["extra"] = 1
    return data


@pytest.mark.parametrize(
    ("pattern", "kw"),
    [
        ("不支持的 schema", {"machine": machine_toml(schema=2)}),
        ("不支持的 schema", {"machine": machine_toml(schema="1")}),
        ("缺少 schema", {"machine": _machine_without_schema()}),
        ("engine", {"machine": machine_toml(engine="nginx")}),
        ("l4_engine", {"machine": machine_toml(l4_engine="caddy")}),
        ("tls", {"machine": machine_toml(tls="on")}),
        ("mdns", {"machine": machine_toml(mdns="on")}),
        ("DNS label", {"machine": machine_toml(label="Demo_Host")}),
        ("63 字节", {"machine": machine_toml(label="a" * 64)}),
        ("1–65535", {"machine": machine_toml(http_port=0)}),
        ("必须是整数", {"machine": machine_toml(http_port=True)}),
        ("22", {"machine": machine_toml(http_port=22)}),
        (
            "http_port 与 https_port",
            {"machine": machine_toml(http_port=8080, https_port=8080)},
        ),
        ("未知字段", {"machine": machine_toml(bogus=1)}),
        ("未知字段", {"machine": _machine_with_extra()}),
    ],
)
def test_machine_errors(host, pattern, kw):
    expect_error(host, pattern, **kw)


def test_nav_fields(host):
    config = load(
        host(
            machine=machine_toml(nav={"title": "我的服务", "logo": "logo.svg"}),
            services={"gitea": service_toml("gitea", port=8088)},
        )
    )
    assert config.nav.title == "我的服务"
    assert config.nav.logo == "logo.svg"
    assert config.nav.hosts == ()


def test_nav_hosts(host):
    config = load(
        host(
            machine=machine_toml(nav={"hosts": ["gateway"]}),
            services={"gitea": service_toml("gitea", port=8088)},
        )
    )
    assert config.nav.hosts == ("gateway",)


@pytest.mark.parametrize(
    ("hosts", "pattern"),
    [
        (["gateway", "gateway"], "重复"),
        (["demo-host"], "不能与 label 相同"),
        (["Gate_Way"], "DNS label"),
        (["a" * 64], "63 字节"),
    ],
)
def test_nav_hosts_errors(host, hosts, pattern):
    expect_error(host, pattern, machine=machine_toml(nav={"hosts": hosts}))


def test_nav_hosts_cannot_shadow_service(host):
    expect_error(
        host,
        "同名服务",
        machine=machine_toml(nav={"hosts": ["app"]}),
        services={"app": service_toml("app", port=8088)},
    )


@pytest.mark.parametrize(
    ("pattern", "local"),
    [
        ("lan_ip", local_toml(lan_ip="not-an-ip")),
        ("vpn_ip", local_toml(vpn_ip="192.0.2.300")),
        ("不得写裸 IP", local_toml(hosts={"192.0.2.10": "192.0.2.10"})),
        ("IP 地址", local_toml(hosts={"alias": "not-an-ip"})),
        (
            "不能同时为空",
            local_toml(l4_allow={"lan": [], "vpn": []}),
        ),
        ("CIDR", local_toml(l4_allow={"lan": ["192.0.2.0/33"]})),
    ],
)
def test_local_errors(host, pattern, local):
    expect_error(host, pattern, local=local)


def test_local_unknown_field(host):
    data = local_toml()
    data["extra"] = 1
    expect_error(host, "未知字段", local=data)


def test_one_allow_list_may_be_empty(host):
    config = load(
        host(
            local=local_toml(l4_allow={"lan": [], "vpn": ["192.0.2.128/25"]}),
            services={"gitea": service_toml("gitea", port=8088)},
        )
    )
    assert config.machine.l4_allow.vpn == ("192.0.2.128/25",)


def _service(**fields):
    data = service_toml("gitea")
    data["service"]["port"] = 8088
    data["service"].update(fields)
    return data


@pytest.mark.parametrize(
    ("pattern", "fields"),
    [
        ("主机:端口", {"upstream": "gitea"}),
        ("裸 IP", {"upstream": "192.0.2.10:3000"}),
        ("1–65535", {"upstream": "gitea:0"}),
        ("端口必须是数字", {"upstream": "gitea:http"}),
        ("必须是整数", {"port": True}),
        ("root 目录不存在", {"root": "absent"}),
        ("不能以 / 结尾", {"root": "web", "api": ["/x/"]}),
        ("必须以 / 开头", {"root": "web", "api": ["x"]}),
        ("重复", {"root": "web", "api": ["/x", "/x"]}),
        ("同时配置 root", {"api": ["/x"]}),
        ("未知字段", {"bogus": 1}),
        ("缺少字段 proto", {"l4": [{"port": 2222, "to": "gitea:22"}]}),
        (
            "proto",
            {"l4": [{"port": 2222, "proto": "sctp", "to": "gitea:22"}]},
        ),
        (
            "port_end 不能小于 port",
            {
                "l4": [
                    {
                        "port": 52200,
                        "port_end": 52100,
                        "proto": "udp",
                        "to": "gitea",
                    }
                ]
            },
        ),
        (
            "必须是主机名",
            {
                "l4": [
                    {
                        "port": 52000,
                        "port_end": 52100,
                        "proto": "udp",
                        "to": "gitea:3478",
                    }
                ]
            },
        ),
        (
            "主机:端口",
            {"l4": [{"port": 2222, "proto": "tcp", "to": "gitea"}]},
        ),
        ("缺少字段 proto", {"direct_ports": [{"port": 6881}]}),
        ("主机:端口", {"rewrite_host": "127.0.0.1"}),
    ],
)
def test_service_field_errors(host, pattern, fields):
    expect_error(host, pattern, services={"gitea": _service(**fields)})


def test_slug_must_match_filename(host):
    expect_error(
        host,
        "文件名",
        services={"gitea": service_toml("other", port=8088)},
    )


def test_invalid_slug(host):
    expect_error(
        host,
        "DNS label",
        services={"Gitea": service_toml("Gitea", port=8088)},
    )


def test_missing_upstream(host):
    data = service_toml("gitea", port=8088)
    del data["service"]["upstream"]
    expect_error(host, "缺少字段 upstream", services={"gitea": data})


def test_combined_label_too_long(host):
    expect_error(
        host,
        "63 字节",
        machine=machine_toml(label="a" * 60),
        services={"b" * 10: service_toml("b" * 10, port=8088)},
    )


@pytest.mark.parametrize(
    ("pattern", "lock"),
    [
        ("同时登记", {"a": 8088, "b": 8088}),
        ("DNS label", {"Bad": 8088}),
        ("1–65535", {"a": 0}),
    ],
)
def test_lock_errors(host, pattern, lock):
    expect_error(
        host,
        pattern,
        services={
            "a": service_toml("a", port=8088),
            "b": service_toml("b", port=8089),
        },
        lock=lock,
    )


def test_lock_requires_ports_table(host):
    root = host(services={"a": service_toml("a", port=8088)})
    (root / "ports.lock").write_text("", encoding="utf-8")
    with pytest.raises(GatewayError, match="缺少字段 ports"):
        load(root)


def test_lock_unknown_top_level(host):
    root = host(services={"a": service_toml("a", port=8088)})
    (root / "ports.lock").write_text(
        "[ports]\na = 8088\n\n[extra]\nb = 8089\n", encoding="utf-8"
    )
    with pytest.raises(GatewayError, match="未知字段"):
        load(root)


def test_session_auth_requires_section(host):
    expect_error(
        host,
        r"\[session_auth\]",
        services={"app": service_toml("app", port=8088, auth="session")},
    )


def test_session_auth_hash_format(host):
    expect_error(
        host,
        "pbkdf2_sha256",
        local=local_toml(
            lan_ip="192.0.2.10",
            session_auth={"secret": "0123456789abcdef", "users": {"alice": "plain"}},
        ),
        services={"app": service_toml("app", port=8088, auth="session")},
    )
