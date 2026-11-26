"""跨服务校验：L4 前置条件、端口唯一性、锁保留。"""

import random
import tomllib
import unittest

from gateway_kit.errors import GatewayError
from gateway_kit.ports import SystemPorts, dump_lock
from tests.helpers import HostTestCase, machine_toml, service_toml


class L4Test(HostTestCase):
    def test_l4_requires_nginx(self):
        self.assert_load_error(
            "l4_engine",
            services={
                "gitea": service_toml(
                    "gitea",
                    port=8088,
                    l4=[{"port": 2222, "proto": "tcp", "to": "gitea:22"}],
                )
            },
        )

    def test_nginx_without_l4_is_valid(self):
        with self.host(
            machine=machine_toml(l4_engine="nginx"),
            services={"gitea": service_toml("gitea", port=8088)},
        ) as root:
            self.load(root)

    def test_l4_and_direct_are_exclusive(self):
        self.assert_load_error(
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

    def test_services_may_choose_different_mechanisms(self):
        with self.host(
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
        ) as root:
            self.load(root)


class ClaimTest(HostTestCase):
    def test_duplicate_c_ports(self):
        self.assert_load_error(
            "端口冲突",
            services={
                "a": service_toml("a", port=8088),
                "b": service_toml("b", port=8088),
            },
        )

    def test_c_port_conflicts_with_http_port(self):
        self.assert_load_error(
            "http_port",
            machine=machine_toml(http_port=8088),
            services={"a": service_toml("a", port=8088)},
        )

    def test_c_port_conflicts_with_https_port(self):
        self.assert_load_error(
            "http_port",
            machine=machine_toml(https_port=8088),
            services={"a": service_toml("a", port=8088)},
        )

    def test_c_port_cannot_be_ssh(self):
        self.assert_load_error(
            "22",
            services={"a": service_toml("a", port=22)},
        )

    def test_l4_tcp_conflicts_with_c_port(self):
        self.assert_load_error(
            "端口冲突",
            machine=machine_toml(l4_engine="nginx"),
            services={
                "a": service_toml(
                    "a",
                    port=2222,
                    l4=[{"port": 2222, "proto": "tcp", "to": "a:22"}],
                )
            },
        )

    def test_l4_udp_may_share_number_with_c_port(self):
        with self.host(
            machine=machine_toml(l4_engine="nginx"),
            services={
                "a": service_toml(
                    "a",
                    port=2222,
                    l4=[{"port": 2222, "proto": "udp", "to": "a:22"}],
                )
            },
        ) as root:
            self.load(root)

    def test_direct_may_reuse_number_across_protocols(self):
        with self.host(
            services={
                "qbit": service_toml(
                    "qbit",
                    port=8088,
                    direct_ports=[
                        {"port": 6881, "proto": "tcp"},
                        {"port": 6881, "proto": "udp"},
                    ],
                )
            },
        ) as root:
            self.load(root)

    def test_l4_ranges_cannot_overlap(self):
        self.assert_load_error(
            "端口冲突",
            machine=machine_toml(l4_engine="nginx"),
            services={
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
        )

    def test_range_end_is_inclusive(self):
        self.assert_load_error(
            "端口冲突",
            machine=machine_toml(l4_engine="nginx"),
            services={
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
        )

    def test_direct_conflicts_with_l4(self):
        self.assert_load_error(
            "端口冲突",
            machine=machine_toml(l4_engine="nginx"),
            services={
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
        )


class LockTest(HostTestCase):
    def test_reuse_of_retained_port_is_rejected(self):
        self.assert_load_error(
            "保留",
            services={"a": service_toml("a", port=8088)},
            lock={"retired": 8088},
        )

    def test_explicit_port_wins_over_own_lock_entry(self):
        with self.host(
            services={"a": service_toml("a", port=8089)},
            lock={"a": 8088},
        ) as root:
            config = self.load(root)
            self.assertEqual(config.service_ports["a"], 8089)
            self.assertEqual(config.ports["a"], 8088)

    def test_locked_port_is_reused(self):
        with self.host(
            services={"a": service_toml("a")},
            lock={"a": 8088},
        ) as root:
            config = self.load(root)
            self.assertEqual(config.service_ports["a"], 8088)


class SystemPortTest(HostTestCase):
    def test_c_port_in_ephemeral_range_is_rejected(self):
        with self.host(services={"a": service_toml("a", port=8085)}) as root:
            with self.assertRaisesRegex(GatewayError, "临时端口段"):
                self.load(
                    root,
                    system=SystemPorts(
                        ephemeral=(8080, 8090), listening=frozenset()
                    ),
                )

    def test_missing_port_without_allocate_is_rejected(self):
        self.assert_load_error(
            "未分配",
            services={"a": service_toml("a")},
        )


class AllocationTest(HostTestCase):
    def make_system(self, listening=frozenset()):
        return SystemPorts(ephemeral=(32768, 60999), listening=frozenset(listening))

    def test_allocates_missing_ports_and_keeps_lock(self):
        with self.host(
            services={
                "a": service_toml("a"),
                "b": service_toml("b"),
            },
            lock={"old": 8000},
        ) as root:
            config = self.load(
                root,
                allocate=True,
                system=self.make_system(listening=frozenset({8001})),
                rng=random.Random(0),
            )

            self.assertEqual(config.ports["old"], 8000)
            ports = config.service_ports
            self.assertEqual(set(ports), {"a", "b"})
            for port in ports.values():
                self.assertGreaterEqual(port, 8000)
                self.assertLessEqual(port, 9999)
                self.assertNotIn(port, {8000, 8001, 80, 443, 22})
            self.assertNotEqual(ports["a"], ports["b"])
            self.assertEqual(config.ports["a"], ports["a"])
            self.assertEqual(config.ports["b"], ports["b"])

    def test_allocation_avoids_explicit_port(self):
        with self.host(
            services={
                "a": service_toml("a", port=8088),
                "b": service_toml("b"),
            },
        ) as root:
            config = self.load(
                root,
                allocate=True,
                rng=random.Random(0),
            )
            self.assertEqual(config.service_ports["a"], 8088)
            self.assertNotEqual(config.service_ports["b"], 8088)
            self.assertEqual(set(config.ports), {"b"})

    def test_allocation_avoids_http_port(self):
        with self.host(
            machine=machine_toml(http_port=8088),
            services={"a": service_toml("a")},
        ) as root:
            config = self.load(
                root,
                allocate=True,
                rng=random.Random(0),
            )
            self.assertNotEqual(config.service_ports["a"], 8088)

    def test_allocation_exhaustion(self):
        with self.host(services={"a": service_toml("a")}) as root:
            with self.assertRaisesRegex(GatewayError, "无可用端口"):
                self.load(
                    root,
                    allocate=True,
                    system=SystemPorts(
                        ephemeral=None,
                        listening=frozenset(range(8000, 10000)),
                    ),
                )

    def test_dump_lock_roundtrip(self):
        config = {"b": 8089, "a": 8088}
        text = dump_lock(config)
        self.assertTrue(text.startswith("[ports]\na = 8088\nb = 8089\n"))
        self.assertEqual(tomllib.loads(text)["ports"], config)


if __name__ == "__main__":
    unittest.main()