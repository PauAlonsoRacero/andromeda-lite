"""browser/policy.py — qué puede abrir el visor integrado y con qué perfil (PANE-03, SEC-12).

Regla: el visor NUNCA llega a la API de Andromeda ni a redes privadas, metadatos de nube o equipos de la LAN. La única
excepción es un servidor de desarrollo que el usuario aprueba expresamente (host:puerto), y jamás el puerto de Andromeda.
`allowed()` comprueba el literal de la URL y, si es un nombre, TODAS las direcciones a las que resuelve (un nombre público
que apunta a 127.0.0.1 se bloquea). Es la primera barrera; el motor de la fase 2 deberá repetirla en cada petición porque
un DNS puede cambiar entre la comprobación y la conexión (rebinding)."""
from __future__ import annotations

import ipaddress
import os
import socket
from urllib.parse import urlsplit

_BLOCKED_NAMES = ("localhost", "metadata.google.internal", "metadata", "instance-data")
_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home", ".corp", ".intranet")
_ALLOWED_SCHEMES = ("http", "https")
_MAX_URL = 4000
_APPROVED: set[str] = set()          # «host:puerto» de servidores de desarrollo aprobados por el usuario


def andromeda_ports() -> set[int]:
    ports = {8000, 8771, 8772}
    for k in ("ANDROMEDA_PORT", "PORT"):
        v = os.environ.get(k, "")
        if v.isdigit():
            ports.add(int(v))
    return ports


def _bad_ip(ip: ipaddress._BaseAddress) -> bool:
    if getattr(ip, "ipv4_mapped", None):
        ip = ip.ipv4_mapped
    return (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified
            or (ip.version == 4 and ip in ipaddress.ip_network("100.64.0.0/10")))        # CGNAT


def _key(host: str, port: int | None) -> str:
    return f"{host.lower().strip('[]')}:{port or ''}"


def approve_dev_server(host: str, port: int) -> bool:
    """Aprueba un servidor de desarrollo local. Nunca el de Andromeda."""
    if port in andromeda_ports() or not (1 <= port <= 65535):
        return False
    _APPROVED.add(_key(host, port))
    return True


def revoke_dev_server(host: str, port: int) -> None:
    _APPROVED.discard(_key(host, port))


def approved() -> list[str]:
    return sorted(_APPROVED)


def reason(url: str) -> str | None:
    """None si se puede abrir; si no, el motivo corto (clave para la interfaz)."""
    if not isinstance(url, str) or not url or len(url) > _MAX_URL:
        return "url_invalid"
    try:
        u = urlsplit(url.strip())
        host, port = (u.hostname or "").lower(), u.port
    except ValueError:
        return "url_invalid"
    if u.scheme not in _ALLOWED_SCHEMES or not host:
        return "scheme"
    if u.username or u.password:
        return "credentials"
    local = host in _BLOCKED_NAMES or host.endswith(_BLOCKED_SUFFIXES)
    try:
        ips = [ipaddress.ip_address(host)]
    except ValueError:
        ips = []
        if not local:
            try:
                ips = [ipaddress.ip_address(a[4][0]) for a in socket.getaddrinfo(host, port or 80, proto=socket.IPPROTO_TCP)]
            except (OSError, ValueError):
                return "unresolved"
    if not (local or any(_bad_ip(i) for i in ips)):
        return None
    eff = port or (443 if u.scheme == "https" else 80)
    if eff in andromeda_ports() and (local or all(i.is_loopback or i.is_unspecified for i in ips)):
        return "andromeda"
    if _key(host, port) in _APPROVED or _key(host, eff) in _APPROVED:
        return None
    return "private_network"


async def areason(url: str, timeout: float = 5.0) -> str | None:
    """AUD-016: igual que `reason`, pero la resolución DNS (getaddrinfo, bloqueante) corre en un hilo y con tope: un DNS lento
    no congela el event loop de la API. Un DNS que no contesta a tiempo se trata como «unresolved» (falla cerrado)."""
    import asyncio
    try:
        return await asyncio.wait_for(asyncio.to_thread(reason, url), timeout)
    except asyncio.TimeoutError:
        return "unresolved"


_NAV_TOOLS = ("browser_navigate", "browser_tabs", "browser_tab_new")


def navigation_problem(tool: str, args: dict | None) -> str | None:
    """SA2-03: destino de una navegación del navegador del AGENTE (MCP de Playwright). Fuera de una sesión delegada no se
    comprobaba nada: el agente podía abrir file://, javascript:, la propia interfaz de Andromeda (127.0.0.1:877x, con el token
    de sesión en la página) o equipos de la LAN. Mismas reglas que el visor, sobre el LITERAL (sin DNS aquí: no bloquea el
    bucle; un nombre público que resuelve a una IP privada sigue siendo un límite conocido, como el rebinding)."""
    if str(tool).split("__")[-1] not in _NAV_TOOLS or not isinstance(args, dict):
        return None
    url = args.get("url")
    if url is None or (isinstance(url, str) and url.strip().lower() in ("", "about:blank")):
        return None
    if not isinstance(url, str) or len(url) > _MAX_URL:
        return "dirección no válida"
    try:
        u = urlsplit(url.strip())
        host, port = (u.hostname or "").lower(), u.port
    except ValueError:
        return "dirección no válida"
    if u.scheme.lower() not in _ALLOWED_SCHEMES or not host:
        return f"el navegador del agente solo abre http/https (no «{u.scheme or '?'}:»)"
    if u.username or u.password:
        return "la dirección lleva credenciales"
    local = host in _BLOCKED_NAMES or host.endswith(_BLOCKED_SUFFIXES)
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if not local and (ip is None or not _bad_ip(ip)):
        return None
    eff = port or (443 if u.scheme == "https" else 80)
    if eff in andromeda_ports() and (local or ip.is_loopback or ip.is_unspecified):
        return "el navegador del agente no puede abrir la interfaz ni la API de Andromeda"
    if _key(host, port) in _APPROVED or _key(host, eff) in _APPROVED:
        return None
    return "red local o privada: aprueba antes ese servidor de desarrollo (host:puerto) en el visor"


def allowed(url: str) -> bool:
    return reason(url) is None


def profile() -> dict:
    """Perfil del visor: sin cookies ni almacenamiento compartido con la app, y sin descargas ni permisos."""
    return {"shares_cookies_with_app": False, "storage": "ephemeral", "downloads": "deny", "permissions": "deny",
            "passwords": "never_fill", "popups": "deny", "sandbox": "allow-scripts allow-forms"}      # AUD-016: sin popups que escapen del sandbox


# ── UI-B: ¿se puede ENMARCAR? (la CSP de la app solo deja iframes de loopback; un servidor puede negarse con X-Frame-Options) ──
_LOOPBACK = ("localhost", "127.0.0.1", "::1")


def embeddable(url: str) -> bool:
    """La CSP de la interfaz (frame-src) solo admite servidores de desarrollo en loopback: lo demás sale en blanco si se enmarca."""
    try:
        u = urlsplit(url.strip())
        return u.scheme == "http" and (u.hostname or "").lower() in _LOOPBACK and bool(u.port)
    except ValueError:
        return False


def frame_verdict(headers: dict) -> str | None:
    """`frame_denied` si el servidor prohíbe que lo enmarquen (X-Frame-Options o CSP frame-ancestors), si no None."""
    h = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
    xfo = h.get("x-frame-options", "").strip().lower()
    if xfo in ("deny", "sameorigin") or xfo.startswith("allow-from"):
        return "frame_denied"
    for parte in h.get("content-security-policy", "").split(";"):
        p = parte.strip().lower()
        if p.startswith("frame-ancestors"):
            valores = p.split()[1:]
            if "*" not in valores and not any(v.startswith(("http://localhost", "http://127.0.0.1", "http:", "http://*")) for v in valores):
                return "frame_denied"
    return None


async def probe_local(url: str, timeout: float = 2.0) -> dict:
    """Solo para un servidor local YA aprobado: ¿responde? ¿deja que lo enmarquen? (una petición GET, sin cookies ni token)."""
    import httpx
    try:
        async with httpx.AsyncClient(timeout=timeout, trust_env=False, follow_redirects=False) as c:
            r = await c.get(url, headers={"Accept": "text/html"})
        return {"reachable": True, "status": r.status_code, "frame": frame_verdict(dict(r.headers))}
    except Exception:                                    # noqa: BLE001 — servidor parado o puerto cerrado: es un dato
        return {"reachable": False, "status": None, "frame": None}
