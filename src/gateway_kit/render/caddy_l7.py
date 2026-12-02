"""Caddyfile 生成：默认站点、A/B、C 与公共反代片段。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..config import Config, Service

TAB = "\t"


def render_caddyfile(config: Config, header: str) -> str:
    machine = config.machine
    nav_hosts = [f"{machine.label}.local", "localhost", "127.0.0.1"]
    for alias in config.nav.hosts:
        nav_hosts.append(f"{alias}.{machine.label}.local")
        nav_hosts.append(f"{alias}-{machine.label}.local")
    if machine.lan_ip is not None:
        nav_hosts.append(machine.lan_ip)
    if machine.vpn_ip is not None:
        nav_hosts.append(machine.vpn_ip)

    internal = machine.tls == "internal"
    global_lines = [
        f"{TAB}auto_https {'disable_redirects' if internal else 'off'}",
    ]
    if internal and machine.lan_ip is not None:
        global_lines.append(f"{TAB}default_sni {machine.lan_ip}")
    ca_handler: list[str] = []
    if internal:
        ca_handler = [
            f"{TAB}handle /ca.crt {{",
            f"{TAB}{TAB}root * /data/caddy/pki/authorities/local",
            f"{TAB}{TAB}rewrite * /root.crt",
            f"{TAB}{TAB}file_server",
            f"{TAB}}}",
        ]

    lines = [
        header,
        "{",
        *global_lines,
        "}",
        "",
        f":{machine.http_port} {{",
        f"{TAB}log {{",
        f"{TAB}{TAB}output stderr",
        f"{TAB}}}",
        f"{TAB}@nav host {' '.join(nav_hosts)}",
        f"{TAB}handle /health {{",
        f'{TAB}{TAB}respond "ok" 200',
        f"{TAB}}}",
        *ca_handler,
        f"{TAB}handle @nav {{",
        f"{TAB}{TAB}root * /srv",
        f"{TAB}{TAB}try_files {{path}} /index.html",
        f"{TAB}{TAB}file_server",
        f"{TAB}}}",
        f"{TAB}handle {{",
        f'{TAB}{TAB}respond "unknown host" 404',
        f"{TAB}}}",
        "}",
    ]

    if internal:
        secure_hosts = [f"https://{host}" for host in nav_hosts]
        lines.extend(
            [
                "",
                f"{', '.join(secure_hosts)} {{",
                f"{TAB}tls internal",
                f"{TAB}log {{",
                f"{TAB}{TAB}output stderr",
                f"{TAB}}}",
                f"{TAB}handle /health {{",
                f'{TAB}{TAB}respond "ok" 200',
                f"{TAB}}}",
                f"{TAB}handle /ca.crt {{",
                f"{TAB}{TAB}root * /data/caddy/pki/authorities/local",
                f"{TAB}{TAB}rewrite * /root.crt",
                f"{TAB}{TAB}file_server",
                f"{TAB}}}",
                f"{TAB}handle {{",
                f"{TAB}{TAB}root * /srv",
                f"{TAB}{TAB}try_files {{path}} /index.html",
                f"{TAB}{TAB}file_server",
                f"{TAB}}}",
                "}",
            ]
        )

    lines.extend(["", "import conf.d/*.caddyfile"])
    return "\n".join(lines) + "\n"


def render_service_site(config: Config, service: Service, header: str) -> str:
    machine = config.machine
    port = config.service_ports[service.slug]
    if machine.tls == "internal":
        ab_port = machine.https_port
        suffix = "" if ab_port in (80, 443) else f":{ab_port}"
        primary = f"https://{service.slug}.{machine.label}.local{suffix}"
        alternate = f"https://{service.slug}-{machine.label}.local{suffix}"
        hosts = [machine.lan_ip, "127.0.0.1", "localhost"]
        if machine.vpn_ip is not None:
            hosts.append(machine.vpn_ip)
        addresses = ", ".join(f"https://{host}:{port}" for host in hosts)
        tls = [f"{TAB}tls internal"]
    else:
        primary = f"http://{service.slug}.{machine.label}.local:{machine.http_port}"
        alternate = f"http://{service.slug}-{machine.label}.local:{machine.http_port}"
        addresses = f":{port}"
        tls = []
    handler = [f"{TAB}{line}" for line in _handler(service)]
    body = _session_gate(handler) if service.auth == "session" else handler

    lines = [
        header,
        f"{primary}, {alternate} {{",
        f"{TAB}log {{",
        f"{TAB}{TAB}output stderr",
        f"{TAB}}}",
        *tls,
        *body,
        "}",
        "",
        f"{addresses} {{",
        f"{TAB}log {{",
        f"{TAB}{TAB}output stderr",
        f"{TAB}}}",
        *tls,
        *body,
        "}",
    ]
    return "\n".join(lines) + "\n"


def _session_gate(handler: list[str]) -> list[str]:
    """同源会话门：登录页挂在 /_auth/ 下，check 的 Set-Cookie 由手工 route 带出。"""
    t2 = TAB * 2
    t3 = TAB * 3
    t4 = TAB * 4
    t5 = TAB * 5
    user = "{http.reverse_proxy.header.Remote-User}"
    cookie = "{http.reverse_proxy.header.Set-Cookie}"
    return [
        f"{TAB}route {{",
        f"{t2}@auth path /_auth/*",
        f"{t2}handle @auth {{",
        f"{t3}uri strip_prefix /_auth",
        f"{t3}reverse_proxy auth:8080",
        f"{t2}}}",
        f"{t2}reverse_proxy auth:8080 {{",
        f"{t3}method GET",
        f"{t3}rewrite /check",
        f"{t3}header_up X-Forwarded-Uri {{uri}}",
        f"{t3}header_up X-Forwarded-Host {{host}}",
        f"{t3}@ok status 2xx",
        f"{t3}handle_response @ok {{",
        f"{t4}route {{",
        f"{t5}request_header -Remote-User",
        f'{t5}@has_user not vars "{user}" ""',
        f'{t5}request_header @has_user Remote-User "{user}"',
        f'{t5}@has_cookie not vars "{cookie}" ""',
        f'{t5}header @has_cookie Set-Cookie "{cookie}"',
        f"{t4}}}",
        f"{t3}}}",
        f"{t2}}}",
        *(TAB + line for line in handler),
        f"{TAB}}}",
    ]


def _handler(service: Service) -> list[str]:
    if service.root is not None:
        return _static_handler(service)
    return _proxy(service)


def _static_handler(service: Service) -> list[str]:
    if not service.api:
        return [
            f"root * /sites/{service.slug}",
            "try_files {path} /index.html",
            "file_server",
        ]

    matcher = " ".join(f"{prefix}*" for prefix in service.api)
    api_proxy = [f"{TAB}{line}" for line in _api_proxy(service)]
    lines = [
        f"@api path {matcher}",
        "handle @api {",
        f"{TAB}request_body {{",
        f"{TAB}{TAB}max_size 32MB",
        f"{TAB}}}",
        *api_proxy,
        "}",
        "handle {",
        f"{TAB}root * /sites/{service.slug}",
        f"{TAB}try_files {{path}} /index.html",
        f"{TAB}file_server",
        "}",
    ]
    return lines


def _proxy(service: Service) -> list[str]:
    lines = [f"reverse_proxy {service.upstream}"]
    if service.rewrite_host is None:
        return lines

    lines[0] += " {"
    lines.extend(
        [
            f"{TAB}header_up Host {service.rewrite_host}",
            f'{TAB}header_up Origin "http://{service.rewrite_host}"',
            f"{TAB}header_up Sec-Fetch-Site same-origin",
            "}",
        ]
    )
    return lines


def _api_proxy(service: Service) -> list[str]:
    lines = [
        f"reverse_proxy {service.upstream} {{",
        f"{TAB}flush_interval -1",
        f"{TAB}transport http {{",
        f"{TAB}{TAB}read_timeout 0",
        f"{TAB}}}",
    ]
    if service.rewrite_host is not None:
        lines.extend(
            [
                f"{TAB}header_up Host {service.rewrite_host}",
                f'{TAB}header_up Origin "http://{service.rewrite_host}"',
                f"{TAB}header_up Sec-Fetch-Site same-origin",
            ]
        )
    lines.append("}")
    return lines
