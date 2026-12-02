"""同源会话鉴权服务（grep/单测 + 本地起服务器跑一遍流程）。"""

import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from gateway_auth.app import (
    Settings,
    check_password,
    issue,
    load_settings,
    make_handler,
    safe_next,
    verify,
)

HASH = "pbkdf2_sha256$200000$salt$" + "0" * 64


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _settings(**overrides):
    base = {
        "users": {"alice": HASH},
        "secret": b"0123456789abcdef0123",
        "ttl": 3600,
        "secure": False,
    }
    base.update(overrides)
    return Settings(**base)


def test_load_settings_parses_users():
    env = {"AUTH_USERS": "alice:h1,bob:h2", "AUTH_SECRET": "s", "AUTH_TTL": "60"}
    settings = load_settings(env)
    assert settings.users == {"alice": "h1", "bob": "h2"}
    assert settings.ttl == 60
    assert settings.secure is True


def test_safe_next_rejects_external():
    assert safe_next("/repo/1") == "/repo/1"
    assert safe_next("//evil") == "/"
    assert safe_next("https://evil") == "/"
    assert safe_next(None) == "/"


def test_token_roundtrip_and_tamper():
    settings = _settings()
    token = issue(settings, "alice")
    current = verify(settings, token)
    assert current is not None
    assert current[0] == "alice"
    assert current[1] > 0

    tampered = token[:-2] + ("AA" if not token.endswith("AA") else "BB")
    assert verify(settings, tampered) is None
    assert verify(_settings(secret=b"other-secret-0123456789"), token) is None


def test_token_expiry():
    settings = _settings(ttl=-10)
    assert verify(settings, issue(settings, "alice")) is None


@pytest.mark.parametrize(
    ("password", "expected"),
    [("s3cret", True), ("wrong", False)],
)
def test_check_password(password, expected, monkeypatch):
    import hashlib as hashlib_module

    digest = hashlib_module.pbkdf2_hmac("sha256", b"s3cret", b"salt", 5).hex()
    stored = f"pbkdf2_sha256$5$salt${digest}"
    assert check_password(password, stored) is expected


def test_server_flow(monkeypatch):
    import hashlib as hashlib_module

    digest = hashlib_module.pbkdf2_hmac("sha256", b"s3cret", b"salt", 5).hex()
    stored = f"pbkdf2_sha256$5$salt${digest}"
    settings = _settings(users={"alice": stored})
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(settings))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    opener = urllib.request.build_opener(_NoRedirect)

    try:
        with pytest.raises(urllib.error.HTTPError) as unauthorized:
            opener.open(base + "/check")
        assert unauthorized.value.code == 302
        assert unauthorized.value.headers["Location"].startswith("/_auth/login?next=")

        with pytest.raises(urllib.error.HTTPError) as login:
            opener.open(
                urllib.request.Request(
                    base + "/login",
                    data=b"username=alice&password=s3cret&next=%2Frepo%2F1",
                )
            )
        assert login.value.code == 302
        cookie = login.value.headers["Set-Cookie"]
        assert "app_session=" in cookie
        assert "Domain=" not in cookie
        assert "HttpOnly" in cookie

        request = urllib.request.Request(base + "/check")
        request.add_header("Cookie", cookie.split(";", 1)[0])
        request.add_header("X-Forwarded-Uri", "/repo/1")
        with urllib.request.urlopen(request) as response:
            assert response.status == 200
            assert response.headers["Remote-User"] == "alice"
    finally:
        server.shutdown()
