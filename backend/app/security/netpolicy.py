"""netpolicy.py — modo «Sin red» y registro de conexiones salientes (§4.23-2, §4.16-5).

Toda salida a internet que haga Andromeda por su cuenta (búsqueda, fetch_url, comprobación de
actualizaciones, MCP remotos) pasa por `guard(purpose, url)`: si el modo «Sin red» está activo (o la salida
de red está desactivada en Ajustes) lanza OfflineError; si no, anota la conexión en el panel de red.
Límite honesto: esto controla las llamadas hechas por el código de Andromeda; no impide que un servidor MCP
local o una librería de terceros abra sus propias conexiones.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from urllib.parse import urlparse

MAX_LOG = 500

# AND-06 · valor por defecto seguro de la política de destinos:
#   · SIEMPRE (por defecto) se rechazan los destinos de metadatos de nube y link-local (169.254.0.0/16, fd00:ec2::/32,
#     100.100.100.200, nombres «metadata*»): no hay uso legítimo desde una app de escritorio y son el vector SSRF clásico.
#     Interruptor: `set_block_metadata(False)` (solo pruebas/diagnóstico).
#   · loopback y redes privadas (127.0.0.1 de Ollama, LAN) se PERMITEN por defecto: Lite habla con Ollama en localhost.
#     `set_block_private(True)` es el modo estricto que los rechaza también (opt-in documentado en policy_decl).
_METADATA_HOSTS = frozenset({"metadata", "metadata.google.internal", "instance-data", "instance-data.ec2.internal", "100.100.100.200"})


class OfflineError(Exception):
    pass


_WILDCARD_DNS = ("nip.io", "sslip.io", "xip.io", "traefik.me", "localtest.me", "lvh.me", "local.gd")


def _ip_of(host: str):
    """IP a la que apunta `host` sin resolver DNS: literal IPv4/IPv6 (incluidas formas decimal, hexadecimal y octal de inet_aton, p. ej.
    `2852039166`, `0xa9.0xfe.0xa9.0xfe`, `0251.0376.0251.0376`), IPv4 embebida en NAT64/6to4 y nombres de DNS comodín (`169.254.169.254.nip.io`).
    None si es un nombre normal."""
    import ipaddress
    import re
    import socket
    h = host.strip("[]").lower().rstrip(".")
    if not h:
        return None
    try:
        a = ipaddress.ip_address(h)
    except ValueError:
        a = None
    if a is None and re.fullmatch(r"[0-9a-fx.]+", h) and any(c.isdigit() for c in h):
        try:
            a = ipaddress.ip_address(socket.inet_ntoa(socket.inet_aton(h)))   # formas numéricas históricas
        except (OSError, ValueError):
            a = None
    if a is None:
        for suf in _WILDCARD_DNS:
            if h.endswith("." + suf):
                m = re.search(r"(?<![0-9])(\d{1,3})[.-](\d{1,3})[.-](\d{1,3})[.-](\d{1,3})(?![0-9])", h[: -len(suf) - 1])
                if m:
                    try:
                        a = ipaddress.ip_address(".".join(m.groups()))
                    except ValueError:
                        a = None
                break
    if a is None:
        return None
    if a.version == 6:
        if a.ipv4_mapped:
            return a.ipv4_mapped
        if a in ipaddress.ip_network("64:ff9b::/96") or a in ipaddress.ip_network("2002::/16"):   # NAT64 / 6to4: IPv4 embebida
            emb = ipaddress.ip_address(int(a) & 0xFFFFFFFF) if a in ipaddress.ip_network("64:ff9b::/96") else ipaddress.ip_address((int(a) >> 80) & 0xFFFFFFFF)
            return emb
    return a


def _is_private_literal(host: str) -> bool:
    """IP literal privada, loopback, link-local o de metadatos de nube (169.254.169.254), también en formas numéricas, NAT64/6to4 y DNS
    comodín (nip.io…), y `localhost`. Los demás nombres se validan al resolver (safe_fetch)."""
    h = host.strip("[]").lower().rstrip(".")
    if h == "localhost" or h.endswith(".localhost"):
        return True
    a = _ip_of(h)
    return a is not None and (not a.is_global or a.is_multicast)


def _is_metadata(host: str) -> bool:
    """Metadatos de nube / link-local (IPv4 169.254/16, IPv6 fe80::/10 y fd00:ec2::/32) o nombre conocido de metadatos."""
    import ipaddress
    h = host.strip("[]").lower().rstrip(".")
    if h in _METADATA_HOSTS:
        return True
    a = _ip_of(h)
    if a is None:
        return False
    return a.is_link_local or (a.version == 6 and a in ipaddress.ip_network("fd00:ec2::/32"))


class NetPolicy:
    def __init__(self) -> None:
        self._settings = None
        self._forced_offline: bool | None = None
        self._log: deque[dict] = deque(maxlen=MAX_LOG)
        self._lock = threading.Lock()

    def configure(self, settings) -> None:
        self._settings = settings

    def set_offline(self, value: bool | None) -> None:
        """Forzado en memoria (pruebas / CLI); None = leer de Ajustes."""
        self._forced_offline = value

    def offline(self) -> bool:
        if self._forced_offline is not None:
            return self._forced_offline
        if self._settings is None:
            return False
        from app.platform_support.flags import get_flag
        return get_flag(self._settings, "andromeda_offline_mode") or not get_flag(self._settings, "andromeda_network_egress")

    def set_allowlist(self, hosts) -> None:
        """Lista de salida (5.4): si se define, SOLO esos hosts (y subdominios). None = sin lista."""
        self._allow = None if hosts is None else {h.lower().lstrip(".") for h in hosts}

    def set_block_private(self, value: bool) -> None:
        """Modo de salida estricto: rechaza IP literales privadas/loopback/metadatos en TODA salida de Andromeda (opt-in: hay usos locales legítimos)."""
        self._block_private = bool(value)

    def set_block_metadata(self, value: bool) -> None:
        """AND-06: bloqueo de metadatos de nube/link-local. Por defecto ACTIVO (seguro); desactivarlo es solo para pruebas."""
        self._block_metadata = bool(value)

    def _allowed_host(self, host: str) -> bool:
        a = getattr(self, "_allow", None)
        return a is None or any(host.lower() == h or host.lower().endswith("." + h) for h in a)

    def guard(self, purpose: str, url: str, detail: str = "") -> None:
        host = urlparse(url).hostname or url
        if not self._allowed_host(host):
            self._add(purpose, host, detail, allowed=False)
            raise OfflineError(f"«{host}» no está en la lista de salida permitida.")
        if getattr(self, "_block_metadata", True) and _is_metadata(host):
            self._add(purpose, host, detail, allowed=False)
            raise OfflineError(f"«{host}» es un destino de metadatos/link-local: bloqueado.")
        if getattr(self, "_block_private", False) and _is_private_literal(host):
            self._add(purpose, host, detail, allowed=False)
            raise OfflineError(f"«{host}» es una dirección privada o de metadatos: bloqueada.")
        if self.offline():
            self._add(purpose, host, detail, allowed=False)
            raise OfflineError("Modo «Sin red» activo: Andromeda no hace conexiones salientes.")
        self._add(purpose, host, detail, allowed=True)

    def _add(self, purpose: str, host: str, detail: str, allowed: bool) -> None:
        with self._lock:
            self._log.append({"ts": time.time(), "purpose": purpose, "host": host, "detail": detail[:200], "allowed": allowed})

    def log(self, limit: int = 100) -> list[dict]:
        with self._lock:
            return list(self._log)[-limit:][::-1]

    def clear(self) -> None:
        with self._lock:
            self._log.clear()


policy = NetPolicy()


# ── AND-06: guardia a nivel de TRANSPORTE ────────────────────────────────────────────────────────────────────
# `guarded_client()` devuelve un cliente httpx cuyo transporte llama a `policy.guard` en CADA petición, incluidas las
# redirecciones que siga el propio cliente (httpx pide el transporte por salto). Así el control ya no depende de que
# cada módulo se acuerde de llamar a `guard`. Los clientes nuevos deben crearse con `guarded_client` /
# `guarded_sync_client`; `tests/test_and06_egress_transporte.py` detecta clientes HTTP directos fuera de su baseline.
# Límite honesto: no cubre librerías de terceros ni subprocesos que abran sus propios sockets.
import httpx  # noqa: E402


class GuardedAsyncTransport(httpx.AsyncBaseTransport):
    def __init__(self, purpose: str, inner: httpx.AsyncBaseTransport | None = None, pol: NetPolicy | None = None) -> None:
        self.purpose, self._inner, self._pol = purpose, inner or httpx.AsyncHTTPTransport(), pol

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        (self._pol or policy).guard(self.purpose, str(request.url), request.method)
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


class GuardedTransport(httpx.BaseTransport):
    def __init__(self, purpose: str, inner: httpx.BaseTransport | None = None, pol: NetPolicy | None = None) -> None:
        self.purpose, self._inner, self._pol = purpose, inner or httpx.HTTPTransport(), pol

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        (self._pol or policy).guard(self.purpose, str(request.url), request.method)
        return self._inner.handle_request(request)

    def close(self) -> None:
        self._inner.close()


def guarded_client(purpose: str, *, transport: httpx.AsyncBaseTransport | None = None, **kw) -> httpx.AsyncClient:
    """AsyncClient con guardia de egress por petición. `trust_env=False` y sin redirecciones por defecto (opt-in explícito)."""
    kw.setdefault("trust_env", False)
    kw.setdefault("follow_redirects", False)
    return httpx.AsyncClient(transport=GuardedAsyncTransport(purpose, transport), **kw)


def guarded_sync_client(purpose: str, *, transport: httpx.BaseTransport | None = None, **kw) -> httpx.Client:
    kw.setdefault("trust_env", False)
    kw.setdefault("follow_redirects", False)
    return httpx.Client(transport=GuardedTransport(purpose, transport), **kw)
