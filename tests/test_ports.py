"""本机端口探测与锁文件格式。"""

import unittest

from gateway_kit.ports import (
    parse_ephemeral,
    parse_lsof_listen,
    parse_proc_net_tcp,
)


class EphemeralTest(unittest.TestCase):
    def test_parses_proc_format(self):
        self.assertEqual(parse_ephemeral("32768\t60999\n"), (32768, 60999))

    def test_rejects_reversed_range(self):
        self.assertIsNone(parse_ephemeral("60999 32768"))

    def test_rejects_non_numeric(self):
        self.assertIsNone(parse_ephemeral("abc"))
        self.assertIsNone(parse_ephemeral(""))

    def test_rejects_out_of_bounds(self):
        self.assertIsNone(parse_ephemeral("0 65536"))


class ProcNetTcpTest(unittest.TestCase):
    def test_reads_only_listen_sockets(self):
        text = (
            "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when"
            " retrnsmt   uid  timeout inode\n"
            "   0: 0100007F:1F90 00000000:0000 0A 00000000:00000000 00:00000000"
            " 00000000  1000        0 12345\n"
            "   1: 0100007F:0050 00000000:0000 01 00000000:00000000 00:00000000"
            " 00000000  1000        0 12346\n"
        )
        self.assertEqual(parse_proc_net_tcp(text), {8080})

    def test_ignores_malformed_lines(self):
        self.assertEqual(parse_proc_net_tcp("header\nbroken\n"), set())


class LsofTest(unittest.TestCase):
    def test_reads_port_suffixes(self):
        text = "p1\nn*:8080\nn127.0.0.1:9000\np2\nn[::1]:7070\n"
        self.assertEqual(parse_lsof_listen(text), {8080, 9000, 7070})

    def test_ignores_entries_without_port(self):
        self.assertEqual(parse_lsof_listen("p1\nn*:http\n"), set())


if __name__ == "__main__":
    unittest.main()
