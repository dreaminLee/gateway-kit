"""host:port 到入口 URL 的统一格式。"""

from __future__ import annotations


def http_url(host: str, port: int) -> str:
    suffix = "" if port == 80 else f":{port}"
    return f"http://{host}{suffix}/"


def https_url(host: str, port: int) -> str:
    suffix = "" if port == 443 else f":{port}"
    return f"https://{host}{suffix}/"


def display_url(url: str) -> str:
    return url.removeprefix("http://").removeprefix("https://")
