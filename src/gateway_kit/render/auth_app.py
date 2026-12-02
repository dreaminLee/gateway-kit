"""同源会话鉴权服务的源码（渲染成 generated/auth/app.py）。"""

from __future__ import annotations

SOURCE = '''"""gateway-kit 会话鉴权：同源登录 + host-only cookie。

由 gateway-kit 渲染生成，不要手改。行为：
- GET  /check  供 Caddy 前置校验；无有效会话返回 302 到 /login?next=...
- GET  /login  登录页
- POST /login  校验口令，下发 app_session（不带 Domain，绑定到当前主机）
- GET  /logout 清除会话
"""

import base64
import hashlib
import hmac
import html
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

USERS = {}
for item in os.environ.get("AUTH_USERS", "").split(","):
    if ":" in item:
        name, digest = item.split(":", 1)
        USERS[name.strip()] = digest.strip()
SECRET = os.environ.get("AUTH_SECRET", "").encode()
TTL = int(os.environ.get("AUTH_TTL", "604800"))
SECURE = os.environ.get("AUTH_SECURE", "1") == "1"
COOKIE = "app_session"
ITERATIONS = 200_000


def check_password(password, stored):
    try:
        algo, iters, salt, expected = stored.split("$")
    except ValueError:
        return False
    if algo != "pbkdf2_sha256":
        return False
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode(), salt.encode(), int(iters)
    ).hex()
    return hmac.compare_digest(digest, expected)


def sign(payload):
    return base64.urlsafe_b64encode(
        hmac.new(SECRET, payload.encode(), hashlib.sha256).digest()[:16]
    ).decode().rstrip("=")


def issue(user):
    expiry = int(time.time()) + TTL
    payload = f"{user}|{expiry}"
    return base64.urlsafe_b64encode(f"{payload}|{sign(payload)}".encode()).decode()


def verify(token):
    try:
        raw = base64.urlsafe_b64decode(token.encode()).decode()
    except Exception:
        return None
    parts = raw.rsplit("|", 1)
    if len(parts) != 2:
        return None
    payload, mac = parts
    if not hmac.compare_digest(mac, sign(payload)):
        return None
    user, _, expiry = payload.partition("|")
    if not expiry.isdigit() or int(expiry) < time.time():
        return None
    if user not in USERS:
        return None
    return user, int(expiry)


def page(title, body):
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


class Handler(BaseHTTPRequestHandler):
    server_version = "gateway-auth"

    def log_message(self, fmt, *args):
        pass

    def cookie_user(self):
        for part in self.headers.get("Cookie", "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == COOKIE and value:
                return verify(value)
        return None

    def next_url(self, fallback=None):
        source = parse_qs(urlparse(self.path).query)
        target = (source.get("next") or [None])[0]
        if target is None:
            target = fallback
        if not target or not target.startswith("/") or target.startswith("//"):
            return "/"
        return target

    def send_session(self, user):
        self.send_header(
            "Set-Cookie",
            f"{COOKIE}={issue(user)}; Path=/; Max-Age={TTL}; HttpOnly; "
            f"SameSite=Lax" + ("; Secure" if SECURE else ""),
        )

    def do_GET(self):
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
            if expiry - time.time() < TTL / 2:
                self.send_session(user)
            self.end_headers()
            return
        if path == "/login":
            nxt = html.escape(self.next_url(), quote=True)
            body = (
                "<p>需要登录</p><input name=username placeholder=用户名 autofocus>"
                "<input name=password type=password placeholder=口令>"
                f'<input type=hidden name=next value="{nxt}">'
                "<button>登录</button>"
            )
            data = page("登录", body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if path == "/logout":
            self.send_response(302)
            self.send_header(
                "Set-Cookie",
                f"{COOKIE}=; Path=/; Max-Age=0; HttpOnly"
                + ("; Secure" if SECURE else ""),
            )
            self.send_header("Location", "/")
            self.end_headers()
            return
        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        if urlparse(self.path).path != "/login":
            self.send_response(404)
            self.end_headers()
            return
        length = int(self.headers.get("Content-Length") or 0)
        form = parse_qs(self.rfile.read(length).decode("utf-8", "replace"))
        user = (form.get("username") or [""])[0]
        password = (form.get("password") or [""])[0]
        stored = USERS.get(user)
        if stored is None or not check_password(password, stored):
            data = page(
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
        self.send_header("Location", self.next_url((form.get("next") or [""])[0]))
        self.end_headers()


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
'''
