"""配置加载与字段校验。"""

import unittest
from pathlib import Path

from gateway_kit.config import label_from_hostname
from gateway_kit.errors import GatewayError
from tests.helpers import HostTestCase, local_toml, machine_toml, service_toml


class LoadTest(HostTestCase):
    def test_loads_full_manifest(self):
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
        with self.host(
            machine=machine_toml(l4_engine="nginx", mdns="per-name"),
            local=local_toml(
                vpn_ip="192.0.2.11",
                hosts={"jellyfin-host": "192.0.2.10"},
            ),
            services=services,
            lock={"turn": 8089, "retired": 8092},
        ) as root:
            config = self.load(root)

            self.assertEqual(config.schema, 1)
            self.assertEqual(config.machine.label, "demo-host")
            self.assertEqual(config.machine.l4_engine, "nginx")
            self.assertEqual(config.machine.lan_ip, "192.0.2.10")
            self.assertEqual(config.machine.vpn_ip, "192.0.2.11")
            self.assertEqual(config.machine.hosts["jellyfin-host"], "192.0.2.10")
            self.assertIsNotNone(config.machine.l4_allow)
            self.assertEqual(config.nav.title, "demo-host 服务")

            by_slug = {service.slug: service for service in config.services}
            self.assertEqual(
                config.service_ports,
                {"app": 8091, "coturn": 8090, "gitea": 8088, "turn": 8089},
            )
            self.assertEqual(config.ports["retired"], 8092)
            self.assertEqual(by_slug["turn"].l4[0].port_end, 52100)
            self.assertEqual(by_slug["coturn"].direct_ports[1].proto, "udp")
            self.assertEqual(by_slug["app"].root, (root / "web").resolve())
            self.assertEqual(by_slug["app"].api, ("/sessions", "/events"))
            self.assertEqual(by_slug["app"].rewrite_host, "127.0.0.1:6806")
            self.assertEqual(by_slug["gitea"].l4[0].to, "gitea:22")

    def test_missing_local_file_is_allowed(self):
        with self.host(
            local=None,
            services={"gitea": service_toml("gitea", port=8088)},
        ) as root:
            config = self.load(root)
            self.assertIsNone(config.machine.lan_ip)
            self.assertIsNone(config.machine.l4_allow)

    def test_missing_l4_allow_section_is_allowed(self):
        with self.host(
            local=local_toml(l4_allow=None),
            services={"gitea": service_toml("gitea", port=8088)},
        ) as root:
            config = self.load(root)
            self.assertIsNone(config.machine.l4_allow)

    def test_disabled_service_is_kept(self):
        with self.host(
            services={"gitea": service_toml("gitea", port=8088, enabled=False)},
        ) as root:
            config = self.load(root)
            self.assertFalse(config.services[0].enabled)

    def test_name_defaults_to_slug(self):
        data = service_toml("gitea", port=8088)
        del data["service"]["name"]
        with self.host(services={"gitea": data}) as root:
            self.assertEqual(self.load(root).services[0].name, "gitea")

    def test_empty_services_dir(self):
        with self.host() as root:
            self.assertEqual(self.load(root).services, ())


class FixtureTest(HostTestCase):
    def test_repository_fixture_loads(self):
        root = Path(__file__).parent / "fixtures" / "host-valid"
        config = self.load(root)

        self.assertEqual(config.machine.label, "demo-host")
        self.assertEqual(
            {service.slug for service in config.services},
            {"app", "coturn", "gitea", "hidden", "turn"},
        )
        self.assertEqual(config.service_ports["turn"], 8089)
        self.assertEqual(config.ports["retired"], 8093)
        self.assertEqual(
            {service.slug for service in config.services if service.enabled},
            {"app", "coturn", "gitea", "turn"},
        )
        hidden = next(
            service for service in config.services if service.slug == "hidden"
        )
        self.assertFalse(hidden.nav)
        self.assertFalse(hidden.enabled)


class LabelTest(unittest.TestCase):
    def test_normalizes_hostname(self):
        self.assertEqual(label_from_hostname("My Mac.local"), "my-mac-local")

    def test_truncates_to_63_bytes(self):
        self.assertEqual(label_from_hostname("A" * 80), "a" * 63)

    def test_rejects_empty_or_invalid(self):
        for value in ("", "---", "macbook@"):
            with self.assertRaises(GatewayError):
                label_from_hostname(value)


class MachineTest(HostTestCase):
    def test_unsupported_schema(self):
        self.assert_load_error("不支持的 schema", machine=machine_toml(schema=2))

    def test_string_schema(self):
        self.assert_load_error("不支持的 schema", machine=machine_toml(schema="1"))

    def test_missing_schema(self):
        data = machine_toml()
        del data["schema"]
        self.assert_load_error("缺少 schema", machine=data)

    def test_engine_must_be_caddy(self):
        self.assert_load_error("engine", machine=machine_toml(engine="nginx"))

    def test_invalid_l4_engine(self):
        self.assert_load_error("l4_engine", machine=machine_toml(l4_engine="caddy"))

    def test_invalid_tls(self):
        self.assert_load_error("tls", machine=machine_toml(tls="on"))

    def test_invalid_mdns(self):
        self.assert_load_error("mdns", machine=machine_toml(mdns="on"))

    def test_invalid_label(self):
        self.assert_load_error("DNS label", machine=machine_toml(label="Demo_Host"))

    def test_label_too_long(self):
        self.assert_load_error("63 字节", machine=machine_toml(label="a" * 64))

    def test_http_port_range(self):
        self.assert_load_error("1–65535", machine=machine_toml(http_port=0))

    def test_http_port_bool(self):
        self.assert_load_error("必须是整数", machine=machine_toml(http_port=True))

    def test_http_port_cannot_be_ssh(self):
        self.assert_load_error("22", machine=machine_toml(http_port=22))

    def test_ports_must_differ(self):
        self.assert_load_error(
            "http_port 与 https_port",
            machine=machine_toml(http_port=8080, https_port=8080),
        )

    def test_unknown_machine_field(self):
        self.assert_load_error("未知字段", machine=machine_toml(bogus=1))

    def test_unknown_top_level_field(self):
        data = machine_toml()
        data["extra"] = 1
        self.assert_load_error("未知字段", machine=data)

    def test_nav_fields(self):
        with self.host(
            machine=machine_toml(nav={"title": "我的服务", "logo": "logo.svg"}),
            services={"gitea": service_toml("gitea", port=8088)},
        ) as root:
            config = self.load(root)
            self.assertEqual(config.nav.title, "我的服务")
            self.assertEqual(config.nav.logo, "logo.svg")


class LocalTest(HostTestCase):
    def test_invalid_lan_ip(self):
        self.assert_load_error("lan_ip", local=local_toml(lan_ip="not-an-ip"))

    def test_invalid_vpn_ip(self):
        self.assert_load_error(
            "vpn_ip", local=local_toml(vpn_ip="192.0.2.300")
        )

    def test_hosts_alias_cannot_be_ip(self):
        self.assert_load_error(
            "不得写裸 IP",
            local=local_toml(hosts={"192.0.2.10": "192.0.2.10"}),
        )

    def test_hosts_value_must_be_ip(self):
        self.assert_load_error(
            "IP 地址", local=local_toml(hosts={"alias": "not-an-ip"})
        )

    def test_l4_allow_cannot_be_empty(self):
        self.assert_load_error(
            "不能同时为空",
            local=local_toml(l4_allow={"lan": [], "vpn": []}),
        )

    def test_invalid_cidr(self):
        self.assert_load_error(
            "CIDR", local=local_toml(l4_allow={"lan": ["192.0.2.0/33"]})
        )

    def test_one_allow_list_may_be_empty(self):
        with self.host(
            local=local_toml(l4_allow={"lan": [], "vpn": ["192.0.2.128/25"]}),
            services={"gitea": service_toml("gitea", port=8088)},
        ) as root:
            config = self.load(root)
            self.assertEqual(config.machine.l4_allow.vpn, ("192.0.2.128/25",))

    def test_unknown_local_field(self):
        data = local_toml()
        data["extra"] = 1
        self.assert_load_error("未知字段", local=data)


class ServiceTest(HostTestCase):
    def service_error(self, pattern, slug="gitea", **fields):
        self.assert_load_error(
            pattern,
            services={slug: service_toml(slug, **fields)},
        )

    def test_slug_must_match_filename(self):
        self.assert_load_error(
            "文件名",
            services={"gitea": service_toml("other", port=8088)},
        )

    def test_invalid_slug(self):
        self.assert_load_error(
            "DNS label",
            services={"Gitea": service_toml("Gitea", port=8088)},
        )

    def test_upstream_requires_port(self):
        self.service_error("主机:端口", port=8088, upstream="gitea")

    def test_upstream_cannot_be_bare_ip(self):
        self.service_error("裸 IP", port=8088, upstream="192.0.2.10:3000")

    def test_upstream_port_range(self):
        self.service_error("1–65535", port=8088, upstream="gitea:0")

    def test_upstream_port_must_be_numeric(self):
        self.service_error("端口必须是数字", port=8088, upstream="gitea:http")

    def test_missing_upstream(self):
        data = service_toml("gitea", port=8088)
        del data["service"]["upstream"]
        self.assert_load_error("缺少字段 upstream", services={"gitea": data})

    def test_port_must_be_int(self):
        self.service_error("必须是整数", port=True)

    def test_root_must_exist(self):
        self.service_error("root 目录不存在", port=8088, root="absent")

    def test_api_trailing_slash(self):
        self.service_error("不能以 / 结尾", port=8088, root="web", api=["/x/"])

    def test_api_needs_leading_slash(self):
        self.service_error("必须以 / 开头", port=8088, root="web", api=["x"])

    def test_api_duplicate(self):
        self.service_error("重复", port=8088, root="web", api=["/x", "/x"])

    def test_api_requires_root(self):
        self.service_error("同时配置 root", port=8088, api=["/x"])

    def test_unknown_service_field(self):
        self.service_error("未知字段", port=8088, bogus=1)

    def test_l4_requires_proto(self):
        self.service_error(
            "缺少字段 proto",
            port=8088,
            l4=[{"port": 2222, "to": "gitea:22"}],
        )

    def test_l4_invalid_proto(self):
        self.service_error(
            "proto",
            port=8088,
            l4=[{"port": 2222, "proto": "sctp", "to": "gitea:22"}],
        )

    def test_l4_range_order(self):
        self.service_error(
            "port_end 不能小于 port",
            port=8088,
            l4=[
                {"port": 52200, "port_end": 52100, "proto": "udp", "to": "gitea"}
            ],
        )

    def test_l4_range_target_is_host_only(self):
        self.service_error(
            "必须是主机名",
            port=8088,
            l4=[
                {
                    "port": 52000,
                    "port_end": 52100,
                    "proto": "udp",
                    "to": "gitea:3478",
                }
            ],
        )

    def test_l4_fixed_target_needs_port(self):
        self.service_error(
            "主机:端口",
            port=8088,
            l4=[{"port": 2222, "proto": "tcp", "to": "gitea"}],
        )

    def test_direct_requires_proto(self):
        self.service_error(
            "缺少字段 proto", port=8088, direct_ports=[{"port": 6881}]
        )

    def test_rewrite_host_requires_port(self):
        self.service_error(
            "主机:端口", port=8088, rewrite_host="127.0.0.1"
        )

    def test_combined_label_too_long(self):
        self.assert_load_error(
            "63 字节",
            machine=machine_toml(label="a" * 60),
            services={"b" * 10: service_toml("b" * 10, port=8088)},
        )


class LockTest(HostTestCase):
    def test_duplicate_lock_ports(self):
        self.assert_load_error(
            "同时登记",
            services={
                "a": service_toml("a", port=8088),
                "b": service_toml("b", port=8089),
            },
            lock={"a": 8088, "b": 8088},
        )

    def test_invalid_lock_key(self):
        self.assert_load_error(
            "DNS label",
            services={"a": service_toml("a", port=8088)},
            lock={"Bad": 8088},
        )

    def test_lock_port_range(self):
        self.assert_load_error(
            "1–65535",
            services={"a": service_toml("a", port=8088)},
            lock={"a": 0},
        )

    def test_lock_requires_ports_table(self):
        with self.host(services={"a": service_toml("a", port=8088)}) as root:
            (root / "ports.lock").write_text("", encoding="utf-8")
            with self.assertRaisesRegex(GatewayError, "缺少字段 ports"):
                self.load(root)

    def test_lock_unknown_top_level(self):
        with self.host(services={"a": service_toml("a", port=8088)}) as root:
            (root / "ports.lock").write_text(
                "[ports]\na = 8088\n\n[extra]\nb = 8089\n", encoding="utf-8"
            )
            with self.assertRaisesRegex(GatewayError, "未知字段"):
                self.load(root)


if __name__ == "__main__":
    unittest.main()