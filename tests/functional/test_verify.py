"""verify 探测、观测点与报告（pytest）。"""

import pytest

from gateway_kit import verify
from gateway_kit.cli import main
from gateway_kit.errors import GatewayError
from gateway_kit.render.common import render_config
from gateway_kit.verify import (
    render_table,
    run_verify,
    write_report,
)
from tests.helpers import (
    SYSTEM,
    load,
    local_toml,
    machine_toml,
    service_toml,
)


def _config(host, *, mdns="auto", l4=True):
    root = host(
        machine=machine_toml(l4_engine="nginx" if l4 else "none", mdns=mdns),
        local=local_toml(lan_ip="192.0.2.10"),
        services={
            "app": service_toml(
                "app",
                port=8088,
                l4=([{"port": 2222, "proto": "tcp", "to": "app:22"}] if l4 else []),
            )
        },
    )
    render_config(root, check=False, version="1.2.3", commit="abc", system=SYSTEM)
    return root, load(root)


def _fake_ok(monkeypatch):
    monkeypatch.setattr(verify, "_http_status", lambda url, host=None: (200, None))
    monkeypatch.setattr(verify, "_tcp_status", lambda host, port: (True, "开放"))
    monkeypatch.setattr(
        verify,
        "_resolve_mdns",
        lambda name, config, system: ("192.0.2.10",),
    )


def test_local_checks_pass(host, monkeypatch):
    _root, config = _config(host)
    _fake_ok(monkeypatch)

    result = run_verify(config, system="Linux")

    assert result.failed is False
    checks = {row.check: row for row in result.rows}
    assert checks["health lan"].ok is True
    assert checks["health label"].ok is True
    assert checks["A app"].ok is True
    assert checks["B app"].ok is True
    assert checks["C app"].ok is True
    assert checks["l4 app 2222"].ok is True
    assert checks["mdns demo-host.local"].ok is True
    assert all(
        row.observation == "本机回环" for row in result.rows if "mdns" not in row.check
    )


def test_health_label_falls_back_to_mdns(host, monkeypatch):
    _root, config = _config(host, l4=False)
    monkeypatch.setattr(
        verify,
        "_tcp_status",
        lambda host, port: (True, "开放"),
    )
    monkeypatch.setattr(
        verify,
        "_resolve_mdns",
        lambda name, config, system: ("192.0.2.10",),
    )

    def fake_http(url, host=None):
        if url.startswith("http://demo-host.local"):
            return None, "DNS 解析失败"
        if host == "demo-host.local" and "192.0.2.10" in url:
            return 200, None
        return 200, None

    monkeypatch.setattr(verify, "_http_status", fake_http)
    result = run_verify(config, system="Linux")
    row = next(row for row in result.rows if row.check == "health label")
    assert row.ok is True
    assert "via 192.0.2.10" in row.result


def test_http_404_and_502_are_failures(host, monkeypatch):
    _root, config = _config(host)
    _fake_ok(monkeypatch)

    def fake_http(url, host=None):
        if host == "app.demo-host.local":
            return 404, None
        if url.endswith(":8088/"):
            return 502, None
        return 200, None

    monkeypatch.setattr(verify, "_http_status", fake_http)
    result = run_verify(config, system="Linux")
    by_check = {row.check: row for row in result.rows}

    assert result.failed is True
    assert by_check["A app"].result == "404 Host 未声明"
    assert by_check["C app"].result == "502 上游未启动"


def test_connection_and_tcp_failures(host, monkeypatch):
    _root, config = _config(host)
    _fake_ok(monkeypatch)
    monkeypatch.setattr(
        verify, "_http_status", lambda url, host=None: (None, "连接拒绝")
    )
    monkeypatch.setattr(verify, "_tcp_status", lambda host, port: (False, "连接拒绝"))

    result = run_verify(config, system="Linux")
    assert result.failed is True
    assert any(row.result == "连接拒绝" for row in result.rows)


def test_target_adds_observer_rows(host, monkeypatch):
    _root, config = _config(host)
    _fake_ok(monkeypatch)

    result = run_verify(config, target="192.0.2.20", system="Linux")
    target_rows = [row for row in result.rows if row.observation == "目标 192.0.2.20"]

    assert result.failed is False
    assert any(row.check == "health" for row in target_rows)
    assert any(row.check == "A app" for row in target_rows)
    assert any(row.check == "C app" for row in target_rows)
    assert any(row.check == "l4 app 2222" for row in target_rows)


def test_mdns_off_is_skip(host, monkeypatch):
    _root, config = _config(host, mdns="off", l4=False)
    _fake_ok(monkeypatch)

    result = run_verify(config, system="Linux")
    mdns_rows = [row for row in result.rows if row.check == "mdns"]
    assert mdns_rows[0].ok is None
    assert result.failed is False


def test_mdns_address_mismatch_fails(host, monkeypatch):
    _root, config = _config(host, l4=False)
    _fake_ok(monkeypatch)
    monkeypatch.setattr(
        verify,
        "_resolve_mdns",
        lambda name, config, system: ("192.0.2.99",),
    )
    result = run_verify(config, system="Linux")
    assert result.failed is True
    assert any(row.check.startswith("mdns ") and not row.ok for row in result.rows)


def test_external_script_and_rows(host, monkeypatch):
    _root, config = _config(host, l4=True)
    script = verify._external_script(config, "192.0.2.10")
    assert "curl" in script
    assert "/dev/tcp/$target/" in script
    assert "Host:" in script
    assert "printf 'a:app" in script

    class Completed:
        returncode = 0
        stderr = ""
        stdout = "health\t200\na:app\t200\nb:app\t200\nc:app\t200\nl4:app:2222\topen\n"

    monkeypatch.setattr(verify.subprocess, "run", lambda *args, **kwargs: Completed())
    rows = verify._external_rows(config, "observer")
    assert all(row.observation == "观测机 observer" for row in rows)
    assert all(row.ok is True for row in rows)


def test_external_failure_becomes_row(host, monkeypatch):
    _root, config = _config(host, l4=False)
    _fake_ok(monkeypatch)

    class Completed:
        returncode = 1
        stderr = "permission denied\n"
        stdout = ""

    monkeypatch.setattr(verify.subprocess, "run", lambda *args, **kwargs: Completed())
    result = run_verify(config, external="observer", system="Linux")
    assert result.failed is True
    assert any(row.check == "external" for row in result.rows)


def test_report_and_table(host, monkeypatch):
    root, config = _config(host, l4=False)
    _fake_ok(monkeypatch)
    result = run_verify(config, system="Linux")

    table = render_table(result)
    assert "观测点" in table
    assert "本机回环" in table
    assert "结论" not in table

    report = write_report(config, result)
    text = (root / "generated" / "report.txt").read_text(encoding="utf-8")
    assert report.endswith("report.txt")
    assert "gateway-kit verify" in text
    assert "结论：通过" in text


def test_report_is_ignored_by_render(host, monkeypatch):
    root, config = _config(host, l4=False)
    _fake_ok(monkeypatch)
    write_report(config, run_verify(config, system="Linux"))

    result = render_config(
        root,
        check=False,
        version="1.2.3",
        commit="abc",
        system=SYSTEM,
    )

    assert "report.txt" not in result.removed
    assert (root / "generated" / "report.txt").is_file()
    assert (
        render_config(
            root,
            check=True,
            version="1.2.3",
            commit="abc",
            system=SYSTEM,
        ).consistent
        is True
    )


def test_cli_verify_exit_codes(host, monkeypatch, capsys):
    root, _config_value = _config(host, mdns="off", l4=False)
    _fake_ok(monkeypatch)

    code = main(["--config-dir", str(root), "verify"])
    output = capsys.readouterr()
    assert code == 0
    assert "结论" not in output.out
    assert (root / "generated" / "report.txt").is_file()

    monkeypatch.setattr(verify, "_http_status", lambda url, host=None: (502, None))
    code = main(["--config-dir", str(root), "verify"])
    assert code == 1


def test_invalid_target():
    with pytest.raises(GatewayError):
        verify._validate_target("not-an-ip.")


def test_external_script_follows_tls_mode(host):
    from gateway_kit.verify import _external_script

    plain = _external_script(
        load(host(services={"app": service_toml("app", port=8088)})), "192.0.2.10"
    )
    assert ' -H "Host: $2"' in plain
    assert "https://" not in plain

    tls = _external_script(
        load(
            host(
                machine=machine_toml(tls="internal", https_port=8443),
                local=local_toml(lan_ip="192.0.2.10"),
                services={"app": service_toml("app", port=8088)},
            )
        ),
        "192.0.2.10",
    )
    assert '--resolve "$2:$https_port:$target"' in tls
    assert "curl -k" in tls
    assert '"https://$target:$1/"' in tls


def test_tls_ab_rows_use_curl_resolve(host, monkeypatch):
    root = host(
        machine=machine_toml(tls="internal", https_port=8443, mdns="off"),
        local=local_toml(lan_ip="192.0.2.10"),
        services={"app": service_toml("app", port=8088)},
    )
    config = load(root)

    calls = []

    def fake_curl(url, *, resolve=None, ca=None):
        calls.append((url, resolve, ca))
        return 200, None

    monkeypatch.setattr(verify, "_fetch_ca", lambda config: None)
    monkeypatch.setattr(verify, "_curl_status", fake_curl)
    monkeypatch.setattr(verify, "_tcp_status", lambda host, port: (True, "开放"))
    monkeypatch.setattr(
        verify, "_resolve_mdns", lambda name, config, system: ("192.0.2.10",)
    )

    result = run_verify(config, system="Linux")
    rows = {row.check: row for row in result.rows}

    assert rows["A app"].ok is True
    assert rows["B app"].ok is True
    resolved = [call for call in calls if call[1] is not None]
    assert resolved[0][1] == "app.demo-host.local:8443:127.0.0.1"
    assert resolved[1][1] == "app-demo-host.local:8443:127.0.0.1"


def test_curl_status_returns_error_when_curl_fails(monkeypatch):
    class Result:
        returncode = 6
        stdout = ""
        stderr = "Could not resolve host: x\n"

    monkeypatch.setattr(verify.subprocess, "run", lambda *a, **k: Result())
    status, error = verify._curl_status("https://x/", resolve="x:443:127.0.0.1")
    assert status is None
    assert "Could not resolve host" in (error or "")
