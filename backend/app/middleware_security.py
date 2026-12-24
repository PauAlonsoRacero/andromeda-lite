"""
middleware_security.py — Blindaje de la API de Andromeda.

Capas:
  1. Loopback-only: rechaza conexiones que no vengan de la propia máquina
     (la app es local; nadie de la red debe poder hablar con el backend).
     Desactivable con ANDROMEDA_ALLOW_REMOTE=1 (ej: Docker con proxy propio).
  2. Cabeceras de seguridad en toda respuesta.
  3. Límite de tamaño de body (anti-DoS): 15 MB.
"""
from __future__ import annotations

import re
import os

from app.core.consteq import eq as _eq
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.security.body_limits import DEFAULT_LIMIT as MAX_BODY_BYTES   # SEC-05: tabla única por ruta (el límite lo aplica BodyLimitMiddleware)
_LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def client_allowed(client: str) -> bool:
    """V2-SEC-04: ¿se acepta una conexión de esta IP? Loopback, o el CIDR de confianza configurado. «testclient» (el cliente
    de Starlette) solo cuenta en pruebas (ANDROMEDA_ENVIRONMENT=test): en producción no es una dirección de red."""
    if client in _LOOPBACK or _client_trusted(client):
        return True
    return client == "testclient" and os.environ.get("ANDROMEDA_ENVIRONMENT") == "test"


def check_remote_config() -> None:
    """V2-SEC-04: abrir la API a la red (ANDROMEDA_ALLOW_REMOTE=1) sin inicio de sesión obligatorio no arranca. Loopback no es
    un permiso: quien abre el servidor a la red debe exigir cuenta. Se llama al crear la app (falla pronto y claro)."""
    if os.environ.get("ANDROMEDA_ALLOW_REMOTE") == "1" and os.environ.get("ANDROMEDA_AUTH_REQUIRED") != "1":
        raise RuntimeError("ANDROMEDA_ALLOW_REMOTE=1 exige ANDROMEDA_AUTH_REQUIRED=1: no se abre la API a la red sin inicio de sesión. "
                           "Activa la autenticación o quita ANDROMEDA_ALLOW_REMOTE.")


class WebSocketGuardMiddleware:
    """ASGI puro. `BaseHTTPMiddleware` NO ve los WebSocket, así que antes un WS se saltaba el filtro de origen de red y de Host
    de HTTP. Aquí se aplican las mismas dos barreras ANTES de aceptar (cierre 1008); el token sigue yendo en el primer mensaje
    (el manejador de la ruta lo valida) y nunca en la URL."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "websocket":
            cliente = (scope.get("client") or ("", 0))[0]
            host = dict(scope.get("headers") or []).get(b"host", b"").decode("latin-1")
            remoto_ok = os.environ.get("ANDROMEDA_ALLOW_REMOTE") == "1"
            if (not remoto_ok and not client_allowed(cliente)) or _split_host(host) not in allowed_hosts():
                await receive()                              # consume websocket.connect antes de rechazar
                await send({"type": "websocket.close", "code": 1008})
                return
        await self.app(scope, receive, send)


def _client_trusted(client: str) -> bool:
    """¿La IP del cliente está en ANDROMEDA_TRUSTED_CIDR? Entrada inválida => no."""
    import ipaddress
    raw = os.environ.get("ANDROMEDA_TRUSTED_CIDR", "").strip()
    if not raw or not client:
        return False
    try:
        ip = ipaddress.ip_address(client)
        return any(ip in ipaddress.ip_network(c.strip(), strict=False)
                   for c in raw.split(",") if c.strip())
    except ValueError:
        return False


class SecurityMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        # 1) Solo loopback (salvo opt-out explícito p. ej. en Docker tras proxy)
        if os.environ.get("ANDROMEDA_ALLOW_REMOTE") != "1":
            client = request.client.host if request.client else ""
            # F23: antes se aceptaba CUALQUIER IP que empezara por "172." (incluye
            # 172.16–31.x.x de redes locales reales). Ahora solo el CIDR que se
            # configure expresamente (Docker: ANDROMEDA_TRUSTED_CIDR) y, además,
            # CsrfGuardMiddleware valida siempre la cabecera Host.
            if not client_allowed(client):
                return JSONResponse(
                    status_code=403,
                    content={"error": "Acceso solo permitido desde esta máquina."},
                )

        # 2) El límite de tamaño vive SOLO en BodyLimitMiddleware (core/body_limits.py): cuenta bytes recibidos, también con
        #    Transfer-Encoding: chunked (DBG-011: antes había aquí un segundo chequeo duplicado por Content-Length).

        # 3) Las cabeceras de seguridad las pone UNA sola capa, la más externa (SecurityHeadersMiddleware), para que
        #    también las lleven las respuestas que cortan los middlewares de fuera (CSRF, CORS). Ver apply_security_headers.
        return await call_next(request)


def apply_security_headers(response, path: str) -> None:
    """SEC-06 (G-020): única definición de las cabeceras de seguridad. Antes había dos capas con valores distintos."""
    vista = "/view/" in (path or "")
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    # DENY impedía mostrar cualquier archivo en el visor de artefactos (salía en blanco). EXCEPCIÓN documentada: las vistas
    # previas (/view/) se muestran en un iframe de la propia app y van aisladas por su cabecera CSP "sandbox".
    if vista:
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
    else:
        response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    # Micrófono solo para la propia app (dictado local); cámara y ubicación cerradas. Las vistas previas no lo pueden pedir.
    response.headers.setdefault("Permissions-Policy", f"camera=(), microphone={'()' if vista else '(self)'}, geolocation=()")
    # Ninguna otra web puede incrustar ni leer recursos de la app (imágenes, scripts, el propio index.html).
    response.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")


def is_development() -> bool:
    return os.environ.get("ANDROMEDA_ENVIRONMENT") == "development"


def _extra_origins() -> list[str]:
    return [o.strip() for o in os.environ.get("ANDROMEDA_ALLOWED_ORIGINS", "").split(",") if o.strip()]


def cors_origins() -> list[str]:
    """SEC-06: orígenes con CORS. Vacío salvo en desarrollo (Vite) o si se configuran a propósito."""
    dev = [f"http://{h}" for h in sorted(_DEV_ORIGINS)] if is_development() else []
    return dev + [o if "://" in o else f"http://{o}" for o in _extra_origins()]


def token_allowed_for(headers) -> bool:
    """¿Puede esta petición del index.html llevar el token? Sí si es una navegación (cargar la app en una ventana no deja
    leer la respuesta desde fuera) o si viene del mismo origen. No si es una petición fetch/XHR/subrecurso de otro sitio."""
    sitio = (headers.get("sec-fetch-site") or "").lower()
    modo = (headers.get("sec-fetch-mode") or "").lower()
    if not sitio or sitio in ("same-origin", "none"):
        return True                         # cliente sin Fetch Metadata (CLI, pruebas) o la propia app
    return modo == "navigate"


# ── F21 / F43 / F42 — Anti-CSRF y anti DNS-rebinding ────────────────────────────
# Un POST "simple" (Content-Type: text/plain) desde una web cualquiera no
# necesita preflight CORS, y el puerto de escritorio es estable: sin esta capa
# cualquier página abierta en el navegador podía escribir/borrar archivos o
# llamar a /api/mcp/call. Se exige, en TODOS los routers y por middleware:
#   1) Host local (anti rebinding), 2) Origin propio, 3) token de sesión en
#   X-Andromeda-Token para todo método con efectos, 4) cuerpo JSON/multipart.
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
TOKEN_HEADER = "x-andromeda-token"
COOKIE_NAME = "andromeda_t"
_PUBLIC_READS = frozenset({"/api/health", "/api/health/instance", "/api/session"})   # exactas


def session_cookie_header(token: str) -> str:
    """P32: cookie para que <img>, <audio>, <iframe> y descargas de la propia interfaz lleven el token en las LECTURAS.
    HttpOnly (ningún script la lee) y SameSite=Strict (ninguna web ajena la hace viajar)."""
    return f"{COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Strict"
_BODY_TYPES = ("application/json", "multipart/form-data")
_DEV_ORIGINS = {
    "localhost:5173", "127.0.0.1:5173", "localhost:3000", "127.0.0.1:3000",
}


def _split_host(value: str) -> str:
    """'127.0.0.1:8771' -> '127.0.0.1'; '[::1]:8771' -> '[::1]'."""
    value = (value or "").strip().lower()
    if value.startswith("["):
        return value.split("]")[0] + "]"
    return value.rsplit(":", 1)[0] if value.count(":") == 1 else value


def allowed_hosts() -> set[str]:
    hosts = {"127.0.0.1", "localhost", "::1", "[::1]"}
    hosts |= {h.strip().lower()
              for h in os.environ.get("ANDROMEDA_ALLOWED_HOSTS", "").split(",")
              if h.strip()}
    if os.environ.get("ANDROMEDA_ENVIRONMENT") == "test":
        hosts |= {"test", "testserver", "testclient"}
    return hosts


def _origin_allowed(origin: str, host_header: str) -> bool:
    from urllib.parse import urlsplit
    if not origin or origin == "null":
        return False
    parts = urlsplit(origin)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return False
    netloc = parts.netloc.lower()
    extra = {o.strip().lower().split("://")[-1]
             for o in os.environ.get("ANDROMEDA_ALLOWED_ORIGINS", "").split(",")
             if o.strip()}
    return (netloc == (host_header or "").strip().lower()   # mismo origen
            or (is_development() and netloc in _DEV_ORIGINS)   # SEC-06: Vite solo en desarrollo
            or netloc in extra)


def csp_header_name() -> str:
    return ("Content-Security-Policy-Report-Only"
            if os.environ.get("ANDROMEDA_CSP", "on").lower() == "report-only"
            else "Content-Security-Policy")


def _style_rules() -> list[str]:
    """DBG-012: por defecto `style-src 'self' 'unsafe-inline'` (la interfaz usa atributos style="..." por todas partes).
    Con ANDROMEDA_CSP_STYLE=strict se parte en dos: los atributos style siguen permitidos (`style-src-attr`) pero las
    etiquetas <style> y las hojas inyectadas por script solo valen si vienen del propio origen, que es lo que abre el
    camino a una inyección de CSS. Es opt-in: no se ha probado en los WebView reales (pruébalo con ANDROMEDA_CSP=report-only)."""
    if os.environ.get("ANDROMEDA_CSP_STYLE", "").lower() == "strict":
        return ["style-src 'self'", "style-src-elem 'self'", "style-src-attr 'unsafe-inline'"]
    return ["style-src 'self' 'unsafe-inline'"]


def content_security_policy(index_html: str) -> str | None:
    """CSP de la interfaz (F88). Segunda barrera tras la política de renderizado.

    `script-src 'self'` bloquearía el <script> inline del index.html (capturador
    de errores), así que se autoriza por HASH sha256, no con 'unsafe-inline'.
    ANDROMEDA_CSP=off la desactiva y =report-only solo informa (por si en un
    WebView concreto rompiera algo: se relaja la regla, no se quita la CSP).
    """
    import base64
    import hashlib
    import re
    modo = os.environ.get("ANDROMEDA_CSP", "on").lower()
    if modo == "off":
        return None
    hashes = []
    for body in re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", index_html, re.S | re.I):
        digest = base64.b64encode(hashlib.sha256(body.encode("utf-8")).digest()).decode()
        hashes.append(f"'sha256-{digest}'")
    # pywebview (WebKit en macOS/Linux) inyecta su puente JS con `new Function`; sin 'unsafe-eval' la interfaz muere con EvalError.
    # Solo lo activa desktop.py fuera de Windows (ANDROMEDA_CSP_EVAL=1); el navegador y Windows (WebView2 no lo necesita) no lo llevan.
    ev = ["'unsafe-eval'"] if os.environ.get("ANDROMEDA_CSP_EVAL") == "1" else []
    script_src = " ".join(["'self'", *hashes, *ev])
    return "; ".join([
        "default-src 'self'",
        "img-src 'self' data: blob:",
        "media-src 'self' blob:",             # la voz neuronal se reproduce desde un blob WAV
        "connect-src 'self'",
        f"script-src {script_src}",
        *_style_rules(),
        "font-src 'self' data:",
        # PANE-03: el visor integrado solo enmarca servidores de desarrollo en loopback, y solo tras la comprobación y aprobación
        # (browser/policy.py); el iframe va con sandbox sin allow-same-origin. Cualquier otro origen sigue bloqueado.
        "frame-src 'self' http://localhost:* http://127.0.0.1:*",
        "frame-ancestors 'self'",             # nadie de fuera puede incrustar la app; 'self' (no 'none') porque /view va en iframe propio
        "object-src 'none'",
        "base-uri 'none'",
    ])


_APROBACION_RE = re.compile(r"/(approve|approve_quarantine|grant)/?$")


def _es_aprobacion(path: str) -> bool:
    return bool(_APROBACION_RE.search(path or ""))


class CsrfGuardMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        def deny(status: int, msg: str) -> Response:
            return JSONResponse(status_code=status, content={"error": msg})

        host_header = request.headers.get("host", "")
        if _split_host(host_header) not in allowed_hosts():
            return deny(403, "Host no permitido.")
        if request.method in SAFE_METHODS:
            # P32: con la interfaz servida por el propio backend (escritorio) también las lecturas de /api exigen el
            # token (cabecera o cookie). En modo servidor (nginx sirve la UI) la puerta no aplica.
            path = request.url.path
            if (request.method != "OPTIONS" and getattr(request.app.state, "token_on_reads", False)
                    and path.startswith("/api/") and path.rstrip("/") not in _PUBLIC_READS):
                import hmac
                expected = getattr(request.app.state, "session_token", None) or ""
                sent = request.headers.get(TOKEN_HEADER, "") or request.cookies.get(COOKIE_NAME, "")
                internal = request.headers.get("x-andromeda-internal", "")
                ok = (bool(sent) and bool(expected) and _eq(sent, expected)) or (
                    bool(internal) and _eq(internal, getattr(request.app.state, "internal_token", "") or "\0"))
                if not ok:
                    return deny(403, "Token de sesión ausente o inválido.")
            return await call_next(request)

        # F60: si una migración de datos falló, la app sigue ABIERTA pero solo para leer.
        razon = getattr(request.app.state, "read_only_reason", None)
        if razon and request.url.path.startswith("/api/"):
            return JSONResponse(status_code=503, content={
                "error": f"Modo solo lectura: {razon}", "read_only": True})

        origin = request.headers.get("origin")
        if origin is not None and not _origin_allowed(origin, host_header):
            return deny(403, "Origen no permitido.")

        import hmac
        sent = request.headers.get(TOKEN_HEADER, "")
        expected = getattr(request.app.state, "session_token", None)
        internal = request.headers.get("x-andromeda-internal", "")
        internal_ok = bool(internal) and _eq(
            internal, getattr(request.app.state, "internal_token", "") or "\0")
        token_ok = bool(sent) and bool(expected) and _eq(sent, expected)
        if not (token_ok or internal_ok):
            return deny(403, "Token de sesión ausente o inválido.")
        # AUD-S: aprobar/conceder es un acto de la PERSONA; una llamada interna del backend (cabecera interna) nunca aprueba.
        if internal and _es_aprobacion(request.url.path):
            return deny(403, "Solo una persona puede aprobar.")

        has_body = (request.headers.get("content-length", "0") not in ("", "0")
                    or "transfer-encoding" in request.headers)
        ctype = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if has_body and ctype not in _BODY_TYPES:
            return deny(415, "Content-Type debe ser application/json.")
        return await call_next(request)


class AuthGateMiddleware(BaseHTTPMiddleware):
    """Si ANDROMEDA_AUTH_REQUIRED=1, exige sesión válida para la API."""

    # SA-02 (28-nov): "/api/cloud/" ya no está exento. Con el gate activo (modo servidor) cualquiera de la red podía exportar
    # o BORRAR la cuenta cloud guardada en la máquina sin sesión local (el token de la interfaz no es una credencial: lo
    # recibe todo el que carga la página). La cuenta cloud se usa después de iniciar sesión en local.
    _EXEMPT_PREFIXES = (
        "/api/auth/", "/api/health",
    )

    def __init__(self, app, *, resolve_user):
        super().__init__(app)
        self.resolve_user = resolve_user

    async def dispatch(self, request: Request, call_next) -> Response:
        path = request.url.path
        if (os.environ.get("ANDROMEDA_AUTH_REQUIRED") == "1"
                and path.startswith("/api/")
                and not any(path.startswith(p) for p in self._EXEMPT_PREFIXES)):
            if self.resolve_user(request) is None:
                return JSONResponse(status_code=401,
                                    content={"error": "Sesión requerida", "auth_required": True})
        return await call_next(request)
