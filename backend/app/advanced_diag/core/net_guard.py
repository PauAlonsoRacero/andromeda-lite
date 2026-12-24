"""Single parser for every URL Developer is allowed to connect to: plain-HTTP loopback only (SEC-01).

The same canonical string is what validation approves and what the client connects to, so the two can never disagree.
"""
from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit

_RX = re.compile(r"http://(?P<host>localhost|(?:\d{1,3}\.){3}\d{1,3}|\[[0-9a-f:]+\])(?::(?P<port>\d{1,5}))?/?", re.IGNORECASE)


def parse_loopback_http_url(url: object, default_port: int = 80) -> str:
    """Return the canonical `http://host:port` for a loopback URL, or raise ValueError. No credentials, path, query, fragment or odd numeric hosts."""
    if not isinstance(url, str) or not url or len(url) > 200:
        raise ValueError("URL no válida")
    if any(ord(ch) < 33 or ord(ch) > 126 or ch == "\\" for ch in url):          # control, whitespace, non-ASCII, backslash
        raise ValueError("URL con caracteres no permitidos")
    m = _RX.fullmatch(url)
    if not m:
        raise ValueError("solo se admite http://localhost, http://127.x.x.x o http://[::1] con puerto opcional")
    host = m.group("host").lower()
    if host == "localhost":
        pass
    elif host.startswith("["):
        try:
            ip = ipaddress.IPv6Address(host[1:-1])
        except ValueError as e:
            raise ValueError("IPv6 no válida") from e
        if ip != ipaddress.IPv6Address("::1") or str(ip) != host[1:-1]:
            raise ValueError("solo se admite ::1")
    else:
        try:
            ip4 = ipaddress.IPv4Address(host)                                   # rejects leading zeros and short forms
        except ValueError as e:
            raise ValueError("IPv4 no canónica") from e
        if not ip4.is_loopback or str(ip4) != host:
            raise ValueError("solo se admite loopback 127.x.x.x")
    port = int(m.group("port")) if m.group("port") is not None else default_port
    if not 1 <= port <= 65535:
        raise ValueError("puerto fuera de rango")
    canon = f"http://{host}:{port}"
    sp = urlsplit(canon)                                                         # cross-check with the parser clients use
    if (sp.hostname, sp.port) != split_host_port(canon):
        raise ValueError("URL ambigua")
    return canon


def split_host_port(canon: str) -> tuple[str, int]:
    """(host without brackets, port) from a canonical URL produced by parse_loopback_http_url."""
    sp = urlsplit(canon)
    return sp.hostname or "", sp.port or 0
