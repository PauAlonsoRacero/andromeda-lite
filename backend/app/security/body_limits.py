"""SEC-05 (Plan Maestro v10, G-017/G-028): límites de tamaño del cuerpo, en UN solo sitio y medidos sobre los bytes recibidos.

Antes el límite solo miraba la cabecera Content-Length: un cuerpo enviado con `Transfer-Encoding: chunked` (sin esa cabecera)
entraba entero. Aquí el límite se aplica contando lo que de verdad llega por `receive`, y cada ruta que necesita más (subir
una copia de seguridad, un audio) lo declara en la tabla. Subir el límite general para arreglar una ruta está prohibido.
"""
from __future__ import annotations

import json

MB = 1024 * 1024
DEFAULT_LIMIT = 15 * MB                 # JSON de la API, adjuntos en base64 del chat
BACKUP_UPLOAD = 600 * MB                # un .zip de copia de seguridad (se escribe a disco por trozos)
VOICE_UPLOAD = 26 * MB                  # audio de dictado: media.voice.MAX_BYTES (25 MB) + envoltorio multipart
IMPORT_ZIP_B64 = 28 * MB
SKILL_ZIP_JSON = 28 * MB                # .zip de skill en base64 dentro de JSON: skills.spec.ZIP_MAX_TOTAL (20 MB) × 4/3 + margen

# Prefijo exacto de ruta → límite. Lo que no esté aquí usa DEFAULT_LIMIT.
ROUTE_LIMITS: dict[str, int] = {
    "/api/backup/inspect": BACKUP_UPLOAD + MB,      # + envoltorio multipart
    "/api/voice/transcribe": VOICE_UPLOAD,
    "/api/imports/zip": IMPORT_ZIP_B64 + 64 * 1024,  # base64 y envoltorio JSON
    "/api/skills/import": SKILL_ZIP_JSON,
    "/api/skills/validate": SKILL_ZIP_JSON,
}
# Adjuntos del chat (imágenes en base64): usan DEFAULT_LIMIT para el cuerpo entero y, además, ChatRequest admite como
# mucho MAX_CHAT_IMAGES imágenes (models/schemas.py).
MAX_CHAT_IMAGES = 10


def limit_for(path: str) -> int:
    return ROUTE_LIMITS.get((path or "").rstrip("/"), DEFAULT_LIMIT)


_CUERPO_413 = json.dumps({"error": "Cuerpo demasiado grande.", "error_key": "err.body_too_large"}).encode("utf-8")


class BodyLimitMiddleware:
    """ASGI puro (no rompe el streaming). Corta con 413 en cuanto los bytes recibidos superan el límite de la ruta."""

    def __init__(self, app, limit_for=limit_for):
        self.app = app
        self.limit_for = limit_for

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or scope.get("method") in ("GET", "HEAD", "OPTIONS"):
            return await self.app(scope, receive, send)
        limite = int(self.limit_for(scope.get("path", "")))
        estado = {"recibido": 0, "cortado": False, "iniciada": False}

        async def responder_413():
            estado["cortado"] = True
            if estado["iniciada"]:
                return                                  # ya había respuesta en curso: solo se deja de leer
            await send({"type": "http.response.start", "status": 413,
                        "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(_CUERPO_413)).encode()),
                                    (b"connection", b"close")]})
            await send({"type": "http.response.body", "body": _CUERPO_413})

        declarado = dict(scope.get("headers") or []).get(b"content-length", b"")
        if declarado.isdigit() and int(declarado) > limite:
            return await responder_413()                # no se lee ni un byte

        async def rx():
            if estado["cortado"]:
                return {"type": "http.disconnect"}
            msg = await receive()
            if msg.get("type") == "http.request":
                estado["recibido"] += len(msg.get("body") or b"")
                if estado["recibido"] > limite:
                    await responder_413()
                    return {"type": "http.disconnect"}
            return msg

        async def tx(msg):
            if estado["cortado"]:
                return                                  # la app (o su manejador de errores) ya no escribe nada
            if msg.get("type") == "http.response.start":
                estado["iniciada"] = True
            await send(msg)

        try:
            await self.app(scope, rx, tx)
        except Exception:                               # noqa: BLE001
            if not estado["cortado"]:
                raise                                   # un fallo real de la app sigue su curso


__all__ = ["DEFAULT_LIMIT", "BACKUP_UPLOAD", "VOICE_UPLOAD", "SKILL_ZIP_JSON", "MAX_CHAT_IMAGES", "ROUTE_LIMITS", "limit_for", "BodyLimitMiddleware"]
