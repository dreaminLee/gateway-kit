"""同源会话鉴权服务：口令校验 + host-only cookie。

由 gateway-kit 渲染到主机仓库的 `generated/auth/app.py`，在容器里以
`python /app/app.py` 运行；只依赖标准库，也能单独 `python -m gateway_auth.app` 启动。
接口契约见规格说明里「会话鉴权服务」一节。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import os
import time
from collections.abc import Mapping
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

COOKIE = "app_session"
ITERATIONS = 200_000
LOGIN_PATH = "/login"


@dataclass(frozen=True)
class Settings:
    users: Mapping[str, str]
    secret: bytes
    ttl: int
    secure: bool


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    source = os.environ if env is None else env
    users: dict[str, str] = {}
    for item in source.get("AUTH_USERS", "").split(","):
        if ":" in item:
            name, digest = item.split(":", 1)
            users[name.strip()] = digest.strip()
    return Settings(
        users=users,
        secret=source.get("AUTH_SECRET", "").encode(),
        ttl=int(source.get("AUTH_TTL", "604800")),
        secure=source.get("AUTH_SECURE", "1") == "1",
    )


def check_password(password: str, stored: str) -> bool:
    try:
        algo, iterations, salt, expected = stored.split("$")
    except ValueError:
        return False
    if algo != "pbkdf2_sha256":
        return False
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode(), salt.encode(), int(iterations)
    ).hex()
    return hmac.compare_digest(digest, expected)


def _sign(secret: bytes, payload: str) -> str:
    mac = hmac.new(secret, payload.encode(), hashlib.sha256).digest()[:16]
    return base64.urlsafe_b64encode(mac).decode().rstrip("=")


def issue(settings: Settings, user: str) -> str:
    expiry = int(time.time()) + settings.ttl
    payload = f"{user}|{expiry}"
    raw = f"{payload}|{_sign(settings.secret, payload)}"
    return base64.urlsafe_b64encode(raw.encode()).decode()


def verify(settings: Settings, token: str) -> tuple[str, int] | None:
    try:
        raw = base64.urlsafe_b64decode(token.encode()).decode()
    except (ValueError, UnicodeDecodeError):
        return None
    payload, _, mac = raw.rpartition("|")
    if not payload or not hmac.compare_digest(mac, _sign(settings.secret, payload)):
        return None
    user, _, expiry = payload.partition("|")
    if not expiry.isdigit() or int(expiry) < time.time():
        return None
    if user not in settings.users:
        return None
    return user, int(expiry)


def render_page(title: str, body: str) -> str:
    return (
        "<!doctype html><meta charset=utf-8>"
        "<meta name=viewport content='width=device-width,initial-scale=1'>"
        f"<title>{html.escape(title)}</title>"
        "<style>body{font:15px/1.6 system-ui,sans-serif;background:#f6f7f9;"
        "color:#171a21;display:grid;place-items:center;height:100vh;margin:0}"
        "form{background:#fff;padding:24px;border-radius:14px;"
        "border:1px solid #e5e8ef;min-width:260px}"
        "input{width:100%;padding:8px;margin:6px 0 14px;border:1px solid #e5e8ef;"
        "border-radius:9px;box-sizing:border-box}"
        "button{width:100%;padding:9px;border:0;border-radius:9px;"
        "background:#2f6feb;color:#fff;font-size:15px}"
        "p{margin:0 0 12px;color:#5b6472}</style>"
        f"<form method=post>{body}</form>"
    )


def safe_next(value: str | None) -> str:
    if not value or not value.startswith("/") or value.startswith("//"):
        return "/"
    return value


def make_handler(settings: Settings) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "gateway-auth"

        def log_message(self, format: str, *args: object) -> None:
            return

        def cookie_user(self) -> tuple[str, int] | None:
            for part in self.headers.get("Cookie", "").split(";"):
                name, _, value = part.strip().partition("=")
                if name == COOKIE and value:
                    return verify(settings, value)
            return None

        def send_session(self, user: str) -> None:
            secure = "; Secure" if settings.secure else ""
            self.send_header(
                "Set-Cookie",
                f"{COOKIE}={issue(settings, user)}; Path=/; "
                f"Max-Age={settings.ttl}; HttpOnly; SameSite=Lax{secure}",
            )

        def do_GET(self) -> None:
            path = urlparse(self.path).path
            if path == "/check":
                current = self.cookie_user()
                if current is None:
                    target = self.headers.get("X-Forwarded-Uri") or "/"
                    self.send_response(302)
                    self.send_header("Location", "/_auth/login?next=" + quote(target))
                    self.end_headers()
                    return
                user, expiry = current
                self.send_response(200)
                self.send_header("Remote-User", user)
                if expiry - time.time() < settings.ttl / 2:
                    self.send_session(user)
                self.end_headers()
                return
            if path == LOGIN_PATH:
                nxt = html.escape(
                    safe_next(
                        (parse_qs(urlparse(self.path).query).get("next") or [""])[0]
                    ),
                    quote=True,
                )
                body = (
                    "<p>需要登录</p>"
                    "<input name=username placeholder=用户名 autofocus>"
                    "<input name=password type=password placeholder=口令>"
                    f'<input type=hidden name=next value="{nxt}">'
                    "<button>登录</button>"
                )
                data = render_page("登录", body).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            if path == "/logout":
                secure = "; Secure" if settings.secure else ""
                self.send_response(302)
                self.send_header(
                    "Set-Cookie",
                    f"{COOKIE}=; Path=/; Max-Age=0; HttpOnly{secure}",
                )
                self.send_header("Location", "/")
                self.end_headers()
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self) -> None:
            if urlparse(self.path).path != LOGIN_PATH:
                self.send_response(404)
                self.end_headers()
                return
            length = int(self.headers.get("Content-Length") or 0)
            form = parse_qs(self.rfile.read(length).decode("utf-8", "replace"))
            user = (form.get("username") or [""])[0]
            password = (form.get("password") or [""])[0]
            stored = settings.users.get(user)
            if stored is None or not check_password(password, stored):
                data = render_page(
                    "登录失败",
                    "<p>用户名或口令不正确</p><a href='/_auth/login'>重试</a>",
                ).encode()
                self.send_response(403)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            self.send_response(302)
            self.send_session(user)
            self.send_header("Location", safe_next((form.get("next") or ["/"])[0]))
            self.end_headers()

    return Handler


def main() -> None:
    settings = load_settings()
    ThreadingHTTPServer(("0.0.0.0", 8080), make_handler(settings)).serve_forever()


if __name__ == "__main__":
    main()
