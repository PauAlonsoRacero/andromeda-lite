"""core/errors.py — Respuestas de error uniformes y sin detalles internos (CORE-06).

Formato único de error del servidor:
    {"error": true, "error_key": "err.…", "message": "<texto genérico>", "request_id": "ab12cd34"}
El detalle técnico (tipo de excepción, mensaje, traza) va SOLO al registro, saneado; el usuario recibe una clave
traducible y el `request_id` para encontrarlo en el diagnóstico.

Además, `ErrorScrubMiddleware` es la red de seguridad para cualquier 5xx que se haya escrito a mano: si el cuerpo JSON
trae trazas («Traceback…», «File "/…", line N»), rutas internas (raíz del repo, carpeta personal, _MEIPASS) o le falta
`request_id`, se limpia antes de salir. Las 4xx no se tocan: ahí van los mensajes de validación que el usuario necesita.
"""
from __future__ import annotations

import contextvars
import errno
import json
import logging
import re
import sys
import uuid
from pathlib import Path

logger = logging.getLogger("andromeda.error")

_TRACE = re.compile(r"Traceback \(most recent call last\):.*", re.S)
_FRAME = re.compile(r'File "[^"]+", line \d+[^\n]*')
_MAX_BODY = 256 * 1024


def _internal_roots() -> list[str]:
    roots = {str(Path(__file__).resolve().parents[3]), str(Path(__file__).resolve().parents[2]), str(Path.home())}
    if getattr(sys, "_MEIPASS", None):
        roots.add(str(sys._MEIPASS))
    return sorted((r for r in roots if r and len(r) > 3), key=len, reverse=True)


def scrub_text(s: str) -> str:
    s = _TRACE.sub("[traza omitida]", s)
    s = _FRAME.sub("[marco omitido]", s)
    for r in _internal_roots():
        s = s.replace(r, "…")
    return s


def scrub(obj):
    if isinstance(obj, str):
        return scrub_text(obj)
    if isinstance(obj, list):
        return [scrub(x) for x in obj]
    if isinstance(obj, dict):
        return {k: scrub(v) for k, v in obj.items()}
    return obj


CURRENT_REQUEST_ID: contextvars.ContextVar[str] = contextvars.ContextVar("andromeda_request_id", default="")


def new_request_id() -> str:
    return uuid.uuid4().hex[:8]


def request_id_of(request) -> str:
    rid = getattr(getattr(request, "state", None), "request_id", None) if request is not None else None
    return rid or CURRENT_REQUEST_ID.get() or new_request_id()


_FORMA_CUERPO = re.compile(r"'(list|dict|int|float|bool|str|NoneType)' object has no attribute '(get|items|keys|strip|lower|split|startswith|append)'"
                           r"|object of type '(int|float|bool|NoneType)' has no len\(\)|'(int|float|bool|NoneType)' object is not (iterable|subscriptable)|argument should be a str or an os.PathLike"
                           r"|(int|float)\(\) argument must be a |argument of type '(int|float|bool|NoneType)' is not (iterable|a container)"
                           r"|could not convert string to float|invalid literal for int\(\)|expected string or bytes-like object")


def _json_del_cliente(exc) -> bool:
    """HF121-01: el cuerpo de la petición no es JSON (o no es UTF-8). Solo si falló `Request.json()`: un JSON corrupto
    leído de un archivo o de la base de datos sigue siendo un fallo interno (500)."""
    if not isinstance(exc, (json.JSONDecodeError, UnicodeDecodeError)):
        return False
    tb = exc.__traceback__
    while tb is not None:
        co = tb.tb_frame.f_code
        if co.co_name == "json" and tb.tb_frame.f_globals.get("__name__") == "starlette.requests":
            return True
        tb = tb.tb_next
    return False


def _dato_imposible(exc) -> bool:
    """HF121-01: valores que ningún dato válido puede tener y que solo llegan de fuera (también en la URL de un GET):
    un entero que no cabe en SQLite, un byte nulo en una ruta o un nombre más largo de lo que admite el disco."""
    if isinstance(exc, OverflowError):
        return "too large to convert to SQLite" in str(exc)
    if isinstance(exc, ValueError):
        return "embedded null" in str(exc)
    return isinstance(exc, OSError) and exc.errno == errno.ENAMETOOLONG


def _es_cuerpo_mal_formado(exc, request) -> bool:
    """Un JSON de tipo inesperado (lista en vez de objeto, número en vez de texto) en una escritura es un error del
    cliente (400), no un fallo interno. El detalle sigue yendo al registro con el mismo request_id."""
    if _dato_imposible(exc) or _json_del_cliente(exc):
        return True
    if not isinstance(exc, (AttributeError, TypeError, ValueError)) or request is None:
        return False
    if getattr(request, "method", "GET") not in ("POST", "PUT", "PATCH", "DELETE"):
        return False
    return bool(_FORMA_CUERPO.search(str(exc)))


def public_error(exc: BaseException | None, *, key: str = "err.internal", status: int = 500, request=None,
                 message: str = "Error interno. Consulta el diagnóstico con el identificador.", context: str = ""):
    """Respuesta JSON uniforme. Registra el detalle saneado con el mismo `request_id`."""
    from fastapi.responses import JSONResponse
    rid = request_id_of(request)
    if key == "err.internal" and status == 500 and _es_cuerpo_mal_formado(exc, request):
        key, status, message = "err.invalid_input", 400, "Dato no válido."      # AUD-FUNC: antes un 500 «interno» por un tipo erróneo
    if exc is not None:
        try:
            from app.security.log_redaction import sanitize
            detalle = sanitize(f"{type(exc).__name__}: {exc}")
        except Exception:                                    # noqa: BLE001
            detalle = type(exc).__name__
        logger.error(f"[{rid}] {context or key}: {detalle}", exc_info=exc)
    return JSONResponse(status_code=status, content={"error": True, "error_key": key, "code": key.upper().replace(".", "_"),
                                                     "message": message, "request_id": rid})


class ErrorScrubMiddleware:
    """ASGI puro: solo actúa en respuestas >= 500 con cuerpo JSON pequeño."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            return await self.app(scope, receive, send)
        estado = {"start": None, "chunks": [], "size": 0, "passthrough": False}

        async def _send(msg):
            if msg["type"] == "http.response.start":
                status = msg.get("status", 200)
                ctype = next((v.decode("latin1") for k, v in msg.get("headers", []) if k.lower() == b"content-type"), "")
                if status < 500 or "json" not in ctype:
                    estado["passthrough"] = True
                    return await send(msg)
                estado["start"] = msg
                return None
            if estado["passthrough"] or estado["start"] is None:
                return await send(msg)
            estado["chunks"].append(msg.get("body", b""))
            estado["size"] += len(msg.get("body", b""))
            if msg.get("more_body"):
                if estado["size"] < _MAX_BODY:
                    return None
                estado["passthrough"] = True               # demasiado grande para revisar: sale tal cual, sin cortarlo
                await send(estado["start"])
                return await send({"type": "http.response.body", "body": b"".join(estado["chunks"]), "more_body": True})
            body = b"".join(estado["chunks"])
            start = estado["start"]
            try:
                data = json.loads(body or b"{}")
                if isinstance(data, dict):
                    data = scrub(data)
                    rid = next((v.decode("latin1") for k, v in start.get("headers", []) if k.lower() == b"x-request-id"), "")
                    data.setdefault("request_id", rid or new_request_id())
                    data.setdefault("error", True)
                body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            except ValueError:
                body = scrub_text(body.decode("utf-8", "replace")).encode("utf-8")
            headers = [(k, v) for k, v in start.get("headers", []) if k.lower() != b"content-length"]
            headers.append((b"content-length", str(len(body)).encode()))
            await send({**start, "headers": headers})
            await send({"type": "http.response.body", "body": body, "more_body": False})
            estado["passthrough"] = True                   # lo que quede (no debería) se ignora: ya se envió entero

        return await self.app(scope, receive, _send)
