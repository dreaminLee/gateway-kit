"""跨服务校验与端口分配（pytest）。"""

import random
import tomllib

import pytest

from gateway_kit.errors import GatewayError
from gateway_kit.ports import SystemPorts, dump_lock
from tests.functional.helpers import expect_error
from tests.helpers import load, machine_toml, service_toml


def test_l4_requires_nginx(host):
    expect_error(
        host,
        "l4_engine",
        services={
            "gitea": service_toml(
                "gitea",
                port=8088,
                l4=[{"port": 2222, "proto": "tcp", "to": "gitea:22"}],
            )
        },
    )


def test_nginx_without_l4_is_valid(host):
    load(
        host(
            machine=machine_toml(l4_engine="nginx"),
            services={"gitea": service_toml("gitea", port=8088)},
        )
    )


def test_l4_and_direct_are_exclusive(host):
    expect_error(
        host,
        "同时声明 l4 与 direct_ports",
        machine=machine_toml(l4_engine="nginx"),
        services={
            "gitea": service_toml(
                "gitea",
                port=8088,
                l4=[{"port": 2222, "proto": "tcp", "to": "gitea:22"}],
                direct_ports=[{"port": 6881, "proto": "tcp"}],
            )
        },
    )


def test_services_may_choose_different_mechanisms(host):
    load(
        host(
            machine=machine_toml(l4_engine="nginx"),
            services={
                "gitea": service_toml(
                    "gitea",
                    port=8088,
                    l4=[{"port": 2222, "proto": "tcp", "to": "gitea:22"}],
                ),
                "qbit": service_toml(
                    "qbit",
                    port=8089,
                    direct_ports=[{"port": 6881, "proto": "tcp"}],
                ),
            },
        )
    )


@pytest.mark.parametrize(
    ("pattern", "machine", "services"),
    [
        (
            "端口冲突",
            machine_toml(),
            {
                "a": service_toml("a", port=8088),
                "b": service_toml("b", port=8088),
            },
        ),
        (
            "http_port",
            machine_toml(http_port=8088),
            {"a": service_toml("a", port=8088)},
        ),
        (
            "http_port",
            machine_toml(https_port=8088),
            {"a": service_toml("a", port=8088)},
        ),
        (
            "22",
            machine_toml(),
            {"a": service_toml("a", port=22)},
        ),
        (
            "端口冲突",
            machine_toml(l4_engine="nginx"),
            {
                "a": service_toml(
                    "a",
                    port=2222,
                    l4=[{"port": 2222, "proto": "tcp", "to": "a:22"}],
                )
            },
        ),
        (
            "端口冲突",
            machine_toml(l4_engine="nginx"),
            {
                "a": service_toml(
                    "a",
                    port=8088,
                    l4=[
                        {
                            "port": 52000,
                            "port_end": 52010,
                            "proto": "tcp",
                            "to": "a",
                        }
                    ],
                ),
                "b": service_toml(
                    "b",
                    port=8089,
                    l4=[
                        {
                            "port": 52005,
                            "port_end": 52015,
                            "proto": "tcp",
                            "to": "b",
                        }
                    ],
                ),
            },
        ),
        (
            "端口冲突",
            machine_toml(l4_engine="nginx"),
            {
                "a": service_toml(
                    "a",
                    port=8088,
                    l4=[
                        {
                            "port": 52000,
                            "port_end": 52001,
                            "proto": "tcp",
                            "to": "a",
                        }
                    ],
                ),
                "b": service_toml(
                    "b",
                    port=8089,
                    l4=[{"port": 52001, "proto": "tcp", "to": "b:1"}],
                ),
            },
        ),
        (
            "端口冲突",
            machine_toml(l4_engine="nginx"),
            {
                "a": service_toml(
                    "a",
                    port=8088,
                    direct_ports=[{"port": 5353, "proto": "udp"}],
                ),
                "b": service_toml(
                    "b",
                    port=8089,
                    l4=[{"port": 5353, "proto": "udp", "to": "b:53"}],
                ),
            },
        ),
    ],
)
def test_port_claims(host, pattern, machine, services):
    expect_error(host, pattern, machine=machine, services=services)


def test_l4_udp_may_share_number_with_c_port(host):
    load(
        host(
            machine=machine_toml(l4_engine="nginx"),
            services={
                "a": service_toml(
                    "a",
                    port=2222,
                    l4=[{"port": 2222, "proto": "udp", "to": "a:22"}],
                )
            },
        )
    )


def test_direct_may_reuse_number_across_protocols(host):
    load(
        host(
            services={
                "qbit": service_toml(
                    "qbit",
                    port=8088,
                    direct_ports=[
                        {"port": 6881, "proto": "tcp"},
                        {"port": 6881, "proto": "udp"},
                    ],
                )
            }
        )
    )


def test_reuse_of_retained_port_is_rejected(host):
    expect_error(
        host,
        "保留",
        services={"a": service_toml("a", port=8088)},
        lock={"retired": 8088},
    )


def test_explicit_port_wins_over_own_lock_entry(host):
    config = load(
        host(
            services={"a": service_toml("a", port=8089)},
            lock={"a": 8088},
        )
    )
    assert config.service_ports["a"] == 8089
    assert config.ports["a"] == 8088


def test_locked_port_is_reused(host):
    config = load(
        host(
            services={"a": service_toml("a")},
            lock={"a": 8088},
        )
    )
    assert config.service_ports["a"] == 8088


def test_c_port_in_ephemeral_range_is_rejected(host):
    root = host(services={"a": service_toml("a", port=8085)})
    with pytest.raises(GatewayError, match="临时端口段"):
        load(
            root,
            system=SystemPorts(ephemeral=(8080, 8090), listening=frozenset()),
        )


def test_missing_port_without_allocate_is_rejected(host):
    expect_error(host, "未分配", services={"a": service_toml("a")})


def _system(listening=frozenset()):
    return SystemPorts(ephemeral=(32768, 60999), listening=frozenset(listening))


def test_allocates_missing_ports_and_keeps_lock(host):
    config = load(
        host(
            services={
                "a": service_toml("a"),
                "b": service_toml("b"),
            },
            lock={"old": 8000},
        ),
        allocate=True,
        system=_system(listening=frozenset({8001})),
        rng=random.Random(0),
    )

    assert config.ports["old"] == 8000
    ports = config.service_ports
    assert set(ports) == {"a", "b"}
    for port in ports.values():
        assert 8000 <= port <= 9999
        assert port not in {8000, 8001, 80, 443, 22}
    assert ports["a"] != ports["b"]
    assert config.ports["a"] == ports["a"]
    assert config.ports["b"] == ports["b"]


def test_allocation_avoids_explicit_port(host):
    config = load(
        host(
            services={
                "a": service_toml("a", port=8088),
                "b": service_toml("b"),
            }
        ),
        allocate=True,
        rng=random.Random(0),
    )
    assert config.service_ports["a"] == 8088
    assert config.service_ports["b"] != 8088
    assert set(config.ports) == {"b"}


def test_allocation_avoids_http_port(host):
    config = load(
        host(
            machine=machine_toml(http_port=8088),
            services={"a": service_toml("a")},
        ),
        allocate=True,
        rng=random.Random(0),
    )
    assert config.service_ports["a"] != 8088


def test_allocation_exhaustion(host):
    root = host(services={"a": service_toml("a")})
    with pytest.raises(GatewayError, match="无可用端口"):
        load(
            root,
            allocate=True,
            system=SystemPorts(
                ephemeral=None,
                listening=frozenset(range(8000, 10000)),
            ),
        )


def test_dump_lock_roundtrip():
    config = {"b": 8089, "a": 8088}
    text = dump_lock(config)
    assert text.startswith("[ports]\na = 8088\nb = 8089\n")
    assert tomllib.loads(text)["ports"] == config
