"""本机端口探测与锁文件格式（pytest）。"""

import pytest

from gateway_kit.ports import (
    parse_ephemeral,
    parse_lsof_listen,
    parse_proc_net_tcp,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("32768\t60999\n", (32768, 60999)),
        ("60999 32768", None),
        ("abc", None),
        ("", None),
        ("0 65536", None),
    ],
)
def test_parse_ephemeral(text, expected):
    assert parse_ephemeral(text) == expected


def test_proc_net_tcp_reads_only_listen_sockets():
    text = (
        "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when"
        " retrnsmt   uid  timeout inode\n"
        "   0: 0100007F:1F90 00000000:0000 0A 00000000:00000000 00:00000000"
        " 00000000  1000        0 12345\n"
        "   1: 0100007F:0050 00000000:0000 01 00000000:00000000 00:00000000"
        " 00000000  1000        0 12346\n"
    )
    assert parse_proc_net_tcp(text) == {8080}


def test_proc_net_tcp_ignores_malformed_lines():
    assert parse_proc_net_tcp("header\nbroken\n") == set()


def test_lsof_reads_port_suffixes():
    text = "p1\nn*:8080\nn127.0.0.1:9000\np2\nn[::1]:7070\n"
    assert parse_lsof_listen(text) == {8080, 9000, 7070}


def test_lsof_ignores_entries_without_port():
    assert parse_lsof_listen("p1\nn*:http\n") == set()
