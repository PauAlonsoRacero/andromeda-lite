"""
middleware.py — Middleware de seguridad y robustez para Andromeda.

Rate limiting simple en memoria (no persistido).
Input sanitization para prevenir prompts extremadamente largos.
Request ID injection para trazabilidad.
"""
from app.core.consteq import eq as _eq
import re
import time
import uuid
from collections import defaultdict
from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware


_REQ_ID_OK = re.compile(r"[A-Za-z0-9._-]{1,64}")


class RateLimitMiddleware(BaseHTTPMiddleware):
    """
    Rate limiting simple por IP. Límites:
    - /api/chat: 20 req/min (evitar abuso de generación)
    - /api/sandbox/run: 30 req/min (evitar abuso de ejecución de código)
    - otros: 200 req/min (solo escrituras: las lecturas GET/HEAD/OPTIONS no cuentan, ver dispatch)
    """

    LIMITS = {
        "/api/chat/jobs/":  (200, 60),
        "/api/chat":        (20,  60),   # 20 por minuto
        "/api/sandbox/run": (30,  60),   # 30 por minuto
        "/api/auth/login":  (10,  60),
        "/api/auth/register": (5, 60),
        "/api/vision":      (15,  60),   # 15 por minuto
        "default":          (200, 60),   # 200 por minuto
    }

    # Escrituras baratas y frecuentes de la propia interfaz (registro de pantalla): sin límite.
    SIN_LIMITE = ("/api/diagnostics/client",)

    # G-021: tope de cubos vivos (IP × ruta). En escritorio hay uno o dos; en modo servidor cada IP nueva creaba uno que no
    # se borraba nunca. Las claves sin peticiones dentro de su ventana se purgan como mucho cada PURGE_EVERY segundos.
    MAX_KEYS = 10_000
    PURGE_EVERY = 30.0

    def __init__(self, app, enabled: bool = True):
        super().__init__(app)
        self.enabled = enabled
        # {(ip, path_key): [timestamp, ...]}
        self._counters: dict = defaultdict(list)
        self._last_purge = 0.0

    def _purge(self, now: float, *, force: bool = False) -> None:
        if not force and now - self._last_purge < self.PURGE_EVERY and len(self._counters) <= self.MAX_KEYS:
            return
        self._last_purge = now
        for key in list(self._counters):
            window = self.LIMITS.get(key[1], self.LIMITS["default"])[1]
            vivos = [t for t in self._counters[key] if now - t < window]
            if vivos:
                self._counters[key] = vivos
            else:
                del self._counters[key]
        if len(self._counters) > self.MAX_KEYS:            # aún demasiados: fuera los de actividad más antigua
            orden = sorted(self._counters, key=lambda k: max(self._counters[k]))
            for key in orden[: len(self._counters) - self.MAX_KEYS]:
                del self._counters[key]

    async def dispatch(self, request: Request, call_next):
        if not self.enabled:
            return await call_next(request)

        # Solo aplicar rate limit a rutas API
        if not request.url.path.startswith("/api"):
            return await call_next(request)

        ip = self._identity(request)
        # Lecturas (GET/HEAD/OPTIONS) y el registro de la propia interfaz NO cuentan: la app sondea el progreso del agente cada
        # ~140 ms (stores/agent.js), los eventos de la sesión y el hardware en vivo. Antes compartían el cubo «default»
        # (200/min) con las escrituras: en el registro de Pau (06/11) hubo 558 respuestas 429 durante un trabajo del agente y
        # llegaron a rechazarse POST /api/agent/jobs (su mensaje) y PUT /api/uistate/andromeda_conversations (guardar el chat).
        # El límite sigue para lo que cuesta (chat, sandbox, visión) y para el resto de escrituras.
        if request.method in ("GET", "HEAD", "OPTIONS") or request.url.path.startswith(self.SIN_LIMITE):
            return await call_next(request)
        # Consultar el progreso de una respuesta (/api/chat/jobs/<id>) es una
        # lectura barata que la interfaz hace cada ~100 ms. Contarla contra el
        # límite del chat (20/min) lo agotaba en dos segundos y la app mostraba
        # "Demasiadas peticiones". Crear el trabajo (POST) sí cuenta como chat.

        # La llamada interna que hace el propio backend para generar en
        # streaming no es una petición nueva del usuario: ya se contó al crear
        # el trabajo. Se identifica con un token que solo conoce este proceso.
        _interno = request.headers.get("x-andromeda-internal")
        _tok = getattr(request.app.state, "internal_token", None)
        if _interno and _tok and _eq(_interno, _tok):          # ola6-A: comparación en tiempo constante
            return await call_next(request)

        path_key = self._get_path_key(request.url.path)
        limit, window = self.LIMITS.get(path_key, self.LIMITS["default"])

        now = time.time()
        self._purge(now)
        bucket_key = (ip, path_key)
        # Limpiar entradas antiguas
        self._counters[bucket_key] = [
            t for t in self._counters[bucket_key]
            if now - t < window
        ]

        if len(self._counters[bucket_key]) >= limit:
            remaining_window = int(
                window - (now - min(self._counters[bucket_key]))
            )
            return JSONResponse(
                status_code=429,
                content={
                    "error": True,
                    "code": "RATE_LIMIT_EXCEEDED",
                    "message": f"Demasiadas peticiones. Espera {remaining_window}s.",
                    "retry_after": remaining_window,
                },
                headers={"Retry-After": str(remaining_window)},
            )

        self._counters[bucket_key].append(now)
        response = await call_next(request)
        remaining = limit - len(self._counters[bucket_key])
        response.headers["X-RateLimit-Remaining"] = str(remaining)
        response.headers["X-RateLimit-Limit"] = str(limit)
        return response

    def _identity(self, request: Request) -> str:
        """SEC-06 paso 5: en escritorio todas las peticiones llegan de 127.0.0.1, así que la IP no distingue a nadie. Si la
        petición trae un token de sesión VÁLIDO, el cubo es el de esa sesión (hash del token, nunca el token). Un token
        inválido o ausente cae a la IP: inventarse tokens no abre cubos nuevos."""
        import hashlib
        import hmac
        from app.middleware_security import COOKIE_NAME, TOKEN_HEADER
        sent = request.headers.get(TOKEN_HEADER, "") or request.cookies.get(COOKIE_NAME, "")
        esperado = getattr(request.app.state, "session_token", None) or ""      # el CLI usa el mismo (runtime.json)
        if sent and esperado and _eq(sent, esperado):
            return "sesion:" + hashlib.sha256(sent.encode()).hexdigest()[:16]
        return self._get_ip(request)

    def _get_ip(self, request: Request) -> str:
        """S6: X-Forwarded-For lo puede escribir cualquiera; solo se cree si la conexión viene de un proxy
        declarado en ANDROMEDA_TRUSTED_PROXIES (lista separada por comas, p. ej. el nginx de Docker)."""
        import os
        client = request.client.host if request.client else "unknown"
        trusted = {p.strip() for p in os.environ.get("ANDROMEDA_TRUSTED_PROXIES", "").split(",") if p.strip()}
        forwarded = request.headers.get("X-Forwarded-For")
        if forwarded and client in trusted:
            return forwarded.split(",")[0].strip() or client
        return client

    def _get_path_key(self, path: str) -> str:
        if path.startswith("/api/chat/jobs/"):
            return "/api/chat/jobs/"
        for key in self.LIMITS:
            if key != "default" and (path == key or path.startswith(key + "/")):    # ola6-A: «/api/chat» no es prefijo de «/api/chats»
                return key
        return "default"


class RequestIDMiddleware(BaseHTTPMiddleware):
    """Añade X-Request-ID a todas las respuestas para trazabilidad."""

    async def dispatch(self, request: Request, call_next):
        req_id = request.headers.get("X-Request-ID", "")
        if not _REQ_ID_OK.fullmatch(req_id):                 # ola6-A: el id entra en registros y respuestas: solo caracteres seguros y corto
            req_id = str(uuid.uuid4())[:8]
        request.state.request_id = req_id
        from app.security.errors import CURRENT_REQUEST_ID          # CORE-06: el mismo id en la respuesta de error y en el registro
        CURRENT_REQUEST_ID.set(req_id)
        response = await call_next(request)
        response.headers["X-Request-ID"] = req_id
        return response


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Headers de seguridad básicos."""

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        from app.middleware_security import apply_security_headers      # SEC-06: una sola definición
        apply_security_headers(response, request.url.path)
        return response
