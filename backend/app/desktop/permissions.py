"""permissions.py — PMN-021: matriz de permisos del SISTEMA por función (no confundir con el TrustStore del proyecto).

Estados: not_requested | granted | denied | restricted | unsupported. Solo las funciones con código real piden permiso;
Screen Recording / Accessibility / Full Disk Access NO se piden (no hay función que los necesite; FDA nunca es solución a rutas).
`may_prompt` impide el bucle de solicitudes. Los textos de ayuda son claves i18n `pmn.perm_*`; no se explica cómo desactivar
protecciones ni se pide admin.
NO probado: lectura real de TCC (macOS) ni de la configuración de privacidad de Windows; `from_os_status` mapea valores
DOCUMENTADOS que un adaptador futuro debe entregar, no los ha leído nadie aquí.
"""
from __future__ import annotations

STATES = ("not_requested", "granted", "denied", "restricted", "unsupported")
IMPLEMENTED = frozenset({"microphone", "notifications", "files"})
KNOWN = IMPLEMENTED | {"screen_recording", "accessibility", "full_disk_access", "camera"}
_NEEDS_OS_PROMPT = {"microphone", "notifications"}      # `files` usa diálogos del usuario: sin permiso global

_OS_STATUS = {
    # texto normalizado del SO → estado nuestro
    "authorized": "granted", "allowed": "granted", "allow": "granted", "granted": "granted",
    "denied": "denied", "deny": "denied", "blocked": "denied",
    "restricted": "restricted", "policy": "restricted", "managed": "restricted",
    "notdetermined": "not_requested", "not_determined": "not_requested", "prompt": "not_requested", "unknown": "not_requested",
}
_SETTINGS_HINT = {   # clave i18n por plataforma; la URI concreta es dato de adaptador (sin verificar)
    "darwin": "pmn.perm_hint_mac", "win32": "pmn.perm_hint_win", "linux": "pmn.perm_hint_linux",
}


def support(feature: str, platform: str) -> str:
    """'supported' | 'unsupported' (sin función real o sin concepto en la plataforma)."""
    if feature not in IMPLEMENTED:
        return "unsupported"
    if feature == "files":
        return "supported"
    return "supported" if platform in ("darwin", "win32") else "unsupported"


def from_os_status(feature: str, platform: str, raw) -> str:
    if support(feature, platform) != "supported":
        return "unsupported"
    if feature == "files":
        return "granted"                                  # cada acceso lo concede el diálogo; no hay permiso global
    return _OS_STATUS.get(str(raw or "unknown").strip().lower().replace(" ", ""), "not_requested")


def may_prompt(feature: str, platform: str, state: str, *, user_gesture: bool, prompted_this_session: bool) -> bool:
    """Solo se pide justo a tiempo, con gesto del usuario, una vez por sesión y solo si el SO aún no decidió."""
    return (feature in _NEEDS_OS_PROMPT and support(feature, platform) == "supported" and state == "not_requested"
            and user_gesture and not prompted_this_session)


def guidance(feature: str, platform: str, state: str) -> dict:
    """Qué enseñar en la UI: estado, ayuda para Ajustes del SO (solo si denegado) y fallback que mantiene la app útil."""
    fallback = {"microphone": "pmn.perm_fb_mic", "notifications": "pmn.perm_fb_notify", "files": "pmn.perm_fb_files"}.get(feature, "")
    hint = _SETTINGS_HINT.get(platform, "") if state in ("denied",) else ""
    return {"feature": feature, "state": state, "settings_hint_key": hint, "fallback_key": fallback if state != "granted" else "",
            "requires_admin": False, "can_chat_without": True}


def matrix(platform: str, os_status: dict | None = None) -> dict:
    os_status = os_status or {}
    return {f: from_os_status(f, platform, os_status.get(f)) for f in sorted(KNOWN)}
