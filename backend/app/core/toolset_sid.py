"""AND-84: id de sesión estable para el congelado de herramientas (sin depender de la ventana de historial recortada)."""
from __future__ import annotations

import hashlib

# El frontend envía como mucho las últimas 8 entradas del historial: con >= 8 el primer mensaje ya pudo salir de la ventana.
HISTORY_WINDOW = 8
_ID_FIELDS = ("conversation_id", "chat_id", "session_id")


def _explicit_id(req) -> str:
    for f in _ID_FIELDS:
        v = getattr(req, f, None)
        if isinstance(v, str) and v.strip():
            return v.strip()[:128]
    return ""


def toolset_sid(req) -> str | None:
    """1) id de conversación explícito (estable, distinto por chat); 2) último recurso: hash de proyecto + primer mensaje,
    SOLO si el historial no está recortado (si lo está el primer mensaje cambia entre turnos: sin id estable → None, no se congela)."""
    proyecto = getattr(req, "project_id", "") or ""
    cid = _explicit_id(req)
    if cid:
        return "chat-" + hashlib.sha256(f"{proyecto}\nid:{cid}".encode("utf-8")).hexdigest()[:24]
    hist = [m for m in (getattr(req, "conversation_history", None) or []) if isinstance(m, dict)]
    if len(hist) >= HISTORY_WINDOW:
        return None
    primero = ""
    for m in hist:
        if m.get("role") == "user" and str(m.get("content") or "").strip():
            primero = str(m["content"])
            break
    primero = primero or (getattr(req, "prompt", "") or "")
    if not primero.strip():
        return None
    return "chat-" + hashlib.sha256(f"{proyecto}\n{primero}".encode("utf-8")).hexdigest()[:24]


def toolset_session_key(config: dict, model: str | None) -> str | None:
    """AND-84: clave del congelado de herramientas = sesión + modelo + perfil de huella.

    Sin id de sesión devuelve None (comportamiento anterior, sin congelar). Cambiar de modelo o de perfil produce otra clave,
    así que la selección congelada de otro modelo/perfil nunca se hereda; y otra sesión tampoco."""
    sid = (config or {}).get("session_id") or (config or {}).get("conv_key")
    if not sid:
        return None
    try:
        from app.platform_support import footprint
        perfil = footprint.active()
    except Exception:                                   # noqa: BLE001 — sin perfil legible: clave sin él
        perfil = ""
    return f"{sid}|{model or ''}|{perfil}"
