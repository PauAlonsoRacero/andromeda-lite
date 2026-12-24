"""safe_fetch.py — descarga de páginas con protección SSRF (§4.24-4, Anexo B).

Reglas: solo http/https, sin credenciales, puertos 80/443/8080/8443, sin nombres locales ni IP en formato ambiguo
(decimal/hex/abreviada), el dominio debe resolver SOLO a direcciones públicas, redirecciones manuales validando
CADA salto antes de conectar. Contra DNS rebinding la conexión se FIJA a la IP ya validada (la URL lleva la IP,
`Host` y SNI conservan el nombre, y el certificado se verifica contra el nombre). Tope de tamaño, de tiempo y de
tipo de contenido. El resultado es DATO NO CONFIABLE: quien lo use lo envuelve con wrap_external.

No probado aquí: conexión real con IP fijada (el entorno solo sale por un proxy), resolución DNS real.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import socket
from urllib.parse import urljoin, urlparse, urlunparse

import httpx

from app.security.netpolicy import OfflineError, _is_metadata, policy

_log = logging.getLogger(__name__)

MAX_BYTES = 2 * 1024 * 1024
MAX_REDIRECTS = 5
PUERTOS_OK = {80, 443, 8080, 8443}
ALLOWED_CT = frozenset(("text/html", "application/xhtml+xml", "text/plain", "application/json", "application/pdf"))
UA = "Andromeda/1.2 (+local; lectura a peticion del usuario)"
TIMEOUT = 10.0                       # por fase (conexión/lectura); NO limita el total
DEADLINE = 30.0                      # N3-025: tope TOTAL de fetch (DNS + redirecciones + cuerpo)


MAX_POST_BYTES = 64 * 1024          # P7a: tope del cuerpo que se ENVÍA con post()


class FetchBlocked(Exception):
    pass


def _skill_scope(url: str, method: str = "GET") -> None:
    """NEW-41: con una skill activa que restringe la red, solo sus destinos declarados. Sin skill activa no hace nada."""
    from app.security.skill_network import NetworkDenied, check_url
    try:
        check_url(url, method)
    except NetworkDenied as exc:
        raise FetchBlocked(str(exc)) from None


def _solo_permitidos(url: str, allow_hosts) -> None:
    """AND-211: modo de SOLO lista permitida (por llamada). El host (o un subdominio) debe estar en la lista, en CADA salto."""
    if allow_hosts is None:
        return
    h = (urlparse(url).hostname or "").lower().rstrip(".")
    if not any(h == a.lower().lstrip(".") or h.endswith("." + a.lower().lstrip(".")) for a in allow_hosts):
        raise FetchBlocked(f"«{h}» no está en la lista permitida de esta descarga")


def _guard_salto(url: str, detalle: str = "") -> None:
    """policy.guard; un destino de metadatos/link-local se informa como FetchBlocked «no pública» (mismo contrato que validar_url)."""
    try:
        policy.guard("fetch_url", url, detalle)
    except OfflineError:
        if _is_metadata(urlparse(url).hostname or ""):
            raise FetchBlocked("dirección no pública (metadatos/link-local)") from None
        raise


def ip_permitida(ip: str) -> bool:
    a = ipaddress.ip_address(ip)
    if isinstance(a, ipaddress.IPv6Address):
        if a.ipv4_mapped:
            a = a.ipv4_mapped
        elif a.is_site_local:                        # fec0::/10 (obsoleta): Python la da por «global»
            return False
        else:                                        # AND-211: NAT64 (64:ff9b::/96) y 6to4 (2002::/16) llevan una IPv4 incrustada
            from app.security.netpolicy import _ip_of
            emb = _ip_of(ip)                         # solo ENDURECE: si la IPv4 incrustada es no pública se rechaza; nunca relaja el veredicto de la IPv6
            if emb is not None and emb.version == 4 and not ip_permitida(str(emb)):
                return False
    # is_global descarta privadas, loopback, link-local (169.254.x: metadatos de nube) y CGNAT; NO descarta
    # multicast (224.0.0.0/4 es «global» para Python): se excluye aparte (el Anexo B del prompt lo daba por hecho).
    return a.is_global and not (a.is_multicast or a.is_reserved or a.is_unspecified or a.is_loopback or a.is_link_local)


async def resolver(host: str) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return sorted({i[4][0] for i in infos})


async def validar_url(url: str, resolve=resolver) -> list[str]:
    """Valida la URL y devuelve las IP públicas a las que resuelve."""
    u = urlparse(url)
    if u.scheme not in ("http", "https"):
        raise FetchBlocked(f"esquema no permitido: {u.scheme or 'vacío'}")
    if not u.hostname:
        raise FetchBlocked("URL sin host")
    if u.username or u.password:
        raise FetchBlocked("URL con credenciales")
    try:
        puerto = u.port
    except ValueError:
        raise FetchBlocked("puerto inválido") from None
    if puerto and puerto not in PUERTOS_OK:
        raise FetchBlocked(f"puerto no permitido: {puerto}")
    host = u.hostname
    try:
        ips = [str(ipaddress.ip_address(host))]
    except ValueError:
        try:
            socket.inet_aton(host)            # inet_aton acepta 2130706433, 0x7f.1, 127.1: ambiguas
        except OSError:
            pass
        else:
            raise FetchBlocked("dirección IP en formato ambiguo")
        if host.lower() == "localhost" or host.lower().endswith((".local", ".internal", ".localhost")):
            raise FetchBlocked("nombre de host local")
        try:
            ips = await resolve(host)
        except socket.gaierror as e:
            raise FetchBlocked("no se pudo resolver el dominio") from e
    if not ips:
        raise FetchBlocked("el dominio no resuelve")
    for ip in ips:
        if not ip_permitida(ip):
            raise FetchBlocked(f"dirección no pública ({ip})")
    return ips


def pinned_request(url: str, ip: str) -> tuple[str, dict, dict]:
    """(url con la IP, cabeceras, extensiones): conecta a `ip` conservando Host y SNI del nombre original."""
    u = urlparse(url)
    host = u.hostname or ""
    if host == ip:                                   # ya era una IP literal
        return url, {}, {}
    ip_txt = f"[{ip}]" if ":" in ip else ip
    netloc = ip_txt + (f":{u.port}" if u.port else "")
    nuevo = urlunparse((u.scheme, netloc, u.path or "/", u.params, u.query, ""))
    host_header = host + (f":{u.port}" if u.port else "")
    ext = {"sni_hostname": host} if u.scheme == "https" else {}
    return nuevo, {"Host": host_header}, ext


def _content_length(valor: str | None) -> int:
    """Content-Length como entero >= 0; vacío/ausente = 0. Cualquier otra cosa es un bloqueo controlado, no un ValueError."""
    v = (valor or "").strip()
    if not v:
        return 0
    if not (v.isascii() and v.isdigit()):
        raise FetchBlocked("Content-Length inválido")
    return int(v)


async def fetch(url: str, resolve=resolver, client_factory=None, pin: bool = True, deadline: float | None = None,
                allowed_ct: frozenset | None = None, require_https: bool = False, allow_hosts=None,
                max_bytes: int | None = None) -> dict:
    """Descarga con redirecciones manuales: se valida CADA salto antes de conectar. `deadline` (s) es el tope TOTAL
    (DNS, redirecciones y cuerpo); por defecto DEADLINE. `pin=False` desactiva el fijado de IP: solo para pruebas
    (queda en el registro como aviso y en el resultado como `pinned: False`)."""
    policy.guard("fetch_url", url)
    _solo_permitidos(url, allow_hosts)                         # AND-211: modo solo lista permitida
    _skill_scope(url)                                          # NEW-41: destinos declarados por la skill activa (si la hay)
    if not pin:
        _log.warning("safe_fetch: pin=False (conexión sin fijar a la IP validada) para %s", urlparse(url).hostname)
    limite = DEADLINE if deadline is None else deadline
    try:
        return await asyncio.wait_for(_fetch(url, resolve, client_factory, pin, allowed_ct or ALLOWED_CT,
                                             require_https=require_https, allow_hosts=allow_hosts,
                                             max_bytes=max_bytes), timeout=limite)
    except asyncio.TimeoutError:
        raise FetchBlocked(f"tiempo total agotado ({limite:g}s)") from None


async def post(url: str, data: dict, resolve=resolver, client_factory=None, pin: bool = True, deadline: float | None = None,
               allowed_ct: frozenset | None = None, require_https: bool = False) -> dict:
    """P7a: POST mínimo con cuerpo application/x-www-form-urlencoded. Misma política que fetch (netpolicy, ámbito de skill, IP
    fijada, topes de tamaño y tiempo) y además: cuerpo <= MAX_POST_BYTES y NINGUNA redirección se sigue (ni 301/302/303, que
    cambian el método, ni 307/308, que reenviarían el cuerpo a otro destino): una respuesta 3xx es FetchBlocked. Sirve para
    que el contenido viaje en el cuerpo y no en la URL (registros de proxy, historial)."""
    from urllib.parse import urlencode
    policy.guard("fetch_url", url)
    _skill_scope(url, "POST")
    body = urlencode({k: v for k, v in (data or {}).items() if v is not None}).encode("utf-8")
    if len(body) > MAX_POST_BYTES:
        raise FetchBlocked("cuerpo de la petición demasiado grande")
    if not pin:
        _log.warning("safe_fetch: pin=False (conexión sin fijar a la IP validada) para %s", urlparse(url).hostname)
    limite = DEADLINE if deadline is None else deadline
    try:
        return await asyncio.wait_for(_fetch(url, resolve, client_factory, pin, allowed_ct or ALLOWED_CT, method="POST",
                                             body=body, require_https=require_https), timeout=limite)
    except asyncio.TimeoutError:
        raise FetchBlocked(f"tiempo total agotado ({limite:g}s)") from None


async def _fetch(url: str, resolve, client_factory, pin: bool, allowed_ct: frozenset = ALLOWED_CT, method: str = "GET",
                 body: bytes | None = None, require_https: bool = False, allow_hosts=None,
                 max_bytes: int | None = None) -> dict:
    factory = client_factory or (lambda: httpx.AsyncClient(follow_redirects=False, timeout=TIMEOUT,
                                                           headers={"User-Agent": UA}, trust_env=False))
    async with factory() as client:
        for _ in range(MAX_REDIRECTS + 1):
            if require_https and urlparse(url).scheme != "https":      # NEW-107: OAuth/metadatos exigen https en CADA salto
                raise FetchBlocked("se exige https")
            _solo_permitidos(url, allow_hosts)                 # AND-211: también en cada redirección
            ips = await validar_url(url, resolve)
            ultimo: Exception | None = None
            for ip in ips:                                    # DBG-045: si una IP validada no conecta, se prueban las demás
                real_url, headers, ext = pinned_request(url, ip) if pin else (url, {}, {})
                try:
                    estado, valor = await _un_salto(client, url, real_url, headers, ext, pin, allowed_ct, method, body, max_bytes)
                except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                    ultimo = exc
                    continue
                if estado == "redirect":
                    url = valor
                    break
                return valor
            else:
                raise FetchBlocked(f"no se pudo conectar a ninguna IP validada: {type(ultimo).__name__}") from ultimo
        raise FetchBlocked("demasiadas redirecciones")


async def _un_salto(client, url: str, real_url: str, headers: dict, ext: dict, pin: bool, allowed_ct: frozenset = ALLOWED_CT,
                    method: str = "GET", body: bytes | None = None, max_bytes: int | None = None):
    """Una petición. Devuelve ("redirect", nueva_url) o ("done", resultado)."""
    kw = {}
    if method == "POST":
        headers = {**headers, "Content-Type": "application/x-www-form-urlencoded"}
        kw["content"] = body or b""
    async with client.stream(method, real_url, headers=headers, extensions=ext, **kw) as r:
        if method != "GET" and r.status_code in (301, 302, 303, 307, 308):
            raise FetchBlocked("redirección no permitida en POST")
        if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
            nueva = urljoin(url, r.headers["location"])
            _guard_salto(nueva, "redirección")
            _skill_scope(nueva)                                # NEW-41: una redirección no saca a la skill de sus destinos
            return "redirect", nueva
        ct = r.headers.get("content-type", "").split(";")[0].strip().lower()
        if ct not in allowed_ct:                      # igualdad exacta (antes startswith: «text/plain-evil» pasaba); vacío = no permitido
            raise FetchBlocked(f"tipo de contenido no permitido: {ct or 'ausente'}")
        tope = min(MAX_BYTES, max_bytes) if max_bytes else MAX_BYTES        # AND-211: el tope por llamada solo puede BAJAR el global
        if _content_length(r.headers.get("content-length")) > tope:
            raise FetchBlocked("respuesta demasiado grande")
        buf = bytearray()
        async for chunk in r.aiter_bytes():
            buf += chunk
            if len(buf) > tope:
                raise FetchBlocked("respuesta demasiado grande")
        return "done", {"url": url, "status": r.status_code, "content_type": ct,
                        "body": bytes(buf), "encoding": r.encoding or "utf-8", "pinned": bool(pin)}


_LINK_RE = re.compile(r'href\s*=\s*["\']([^"\'#>\s]+)', re.I)


def extraer_enlaces(html: str, base: str) -> list[str]:
    out, vistos = [], set()
    for h in _LINK_RE.findall(html or ""):
        u = urljoin(base, h)
        if urlparse(u).scheme in ("http", "https") and u not in vistos:
            vistos.add(u)
            out.append(u)
    return out[:200]


# UI7-WEB: en el .app de PyInstaller no viajaba trafilatura/settings.cfg; su DEFAULT_CONFIG quedaba vacío y extract() lanzaba
# NoOptionError('min_extracted_size'), que tumbaba todo el turno de chat («hazme una web como la de este enlace» → error).
# Se pasan siempre unos valores de extracción explícitos, iguales a los de serie de trafilatura 2.x.
_TRAFILATURA_DEFAULTS = {
    "DOWNLOAD_TIMEOUT": "30", "MAX_FILE_SIZE": "20000000", "MIN_FILE_SIZE": "10", "SLEEP_TIME": "5.0",
    "USER_AGENTS": "", "COOKIE": "", "COOKIE_FILE": "", "MAX_REDIRECTS": "2", "SSRF_PROTECTION": "on",
    "INSECURE_SSL_FALLBACK": "off", "MIN_EXTRACTED_SIZE": "250", "MIN_OUTPUT_SIZE": "1", "MIN_OUTPUT_COMM_SIZE": "1",
    "MAX_TREE_SIZE": "", "MIN_DUPLCHECK_SIZE": "100", "MAX_REPETITIONS": "2", "EXTENSIVE_DATE_SEARCH": "on",
    "EXTERNAL_URLS": "off",
}
def _trafilatura_config():
    """Completa EN SU SITIO la configuración global de trafilatura con los valores de serie que falten.

    En sitio porque trafilatura.utils y metadata leen su DEFAULT_CONFIG directamente (no aceptan `config`)."""
    from trafilatura.settings import DEFAULT_CONFIG
    sec = DEFAULT_CONFIG["DEFAULT"]
    for k, v in _TRAFILATURA_DEFAULTS.items():
        if not DEFAULT_CONFIG.has_option("DEFAULT", k):
            sec[k] = v
    return DEFAULT_CONFIG


def extraer_texto(html: bytes, url: str = "") -> dict:
    """Texto principal con trafilatura (descarta nav, footer, scripts)."""
    try:
        import trafilatura
    except ImportError:
        return _extraer_texto_base(html)
    cfg = _trafilatura_config()
    txt = trafilatura.extract(html, url=url, include_comments=False, include_tables=True, favor_precision=True,
                              config=cfg)
    meta = trafilatura.extract_metadata(html, default_url=url)
    return {"title": getattr(meta, "title", None), "text": txt or "", "ok": bool(txt)}


def _extraer_texto_base(html: bytes) -> dict:
    """Extracción sin el complemento opcional. Solo procesa el HTML ya recibido."""
    from lxml import etree
    from lxml import html as lx

    try:
        document = lx.fromstring(html)
    except (etree.ParserError, ValueError):
        return {"title": None, "text": "", "ok": False}
    titles = document.xpath("//title/text()")
    title = titles[0].strip() if titles else None
    for node in document.xpath("//script|//style|//template|//nav|//footer|//header|//aside|//noscript"):
        if node.getparent() is not None:
            node.drop_tree()
    main = document.xpath("//main|//article")
    body = main[0] if main else document.find("body")
    if body is None:
        body = document
    text = "\n".join(" ".join(line.split()) for line in body.itertext() if line.strip())
    return {"title": title, "text": text, "ok": bool(text)}


class UrlProvenance:
    """Regla de procedencia: el modelo solo abre una URL que (a) escribió el usuario, (b) salió en los
    resultados de búsqueda de este turno o (c) es un enlace de una página ya abierta en la conversación.
    Cualquier otra se enseña completa al usuario para que la apruebe (sin probar en uso real)."""

    def __init__(self) -> None:
        self.allowed: set[str] = set()

    @staticmethod
    def _key(url: str) -> str:
        u = urlparse(url)
        return urlunparse((u.scheme.lower(), (u.hostname or "").lower() + (f":{u.port}" if u.port else ""), u.path or "/", "", u.query, ""))

    def add(self, *urls: str) -> None:
        self.allowed.update(self._key(u) for u in urls if u)

    def allows(self, url: str) -> bool:
        return self._key(url) in self.allowed
