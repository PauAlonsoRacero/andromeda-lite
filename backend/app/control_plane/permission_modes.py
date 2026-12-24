"""permission_modes.py — los cinco modos de permisos de Andromeda Code y su traducción al motor (agent/permissions.py).

  manual        pregunta antes de cambiar algo o ejecutar un comando (en el motor, «ask»)
  accept_edits  edita sin preguntar; los comandos preguntan
  auto          como el anterior y, además, ejecuta los comandos de riesgo bajo (agent/command_risk.py)
  plan          solo lee
  dont_ask      para CLI, CI y tareas programadas: lo que preguntaría se deniega. No concede nada y no existe en la interfaz.
No hay ningún modo que se salte los permisos.
"""
from __future__ import annotations

INTERFACE = ("manual", "plan", "accept_edits", "auto")
ALL = (*INTERFACE, "dont_ask")
UNATTENDED_ORIGINS = ("cli", "schedule")


class ModeError(ValueError):
    pass


def normalize(body: dict, default: str | None = None) -> dict:
    """Deja en `body` el modo que entiende el motor. `default` = el de los ajustes de la persona, si la petición no trae ninguno."""
    mode = str(body.get("permission_mode") or default or "")
    if mode == "dont_ask":
        if str(body.get("origin") or "") not in UNATTENDED_ORIGINS:
            raise ModeError("dont_ask solo existe para la CLI y las tareas programadas")
        body.update(permission_mode="ask", unattended=True)
    elif mode == "manual":
        body["permission_mode"] = "ask"
    elif mode:
        body["permission_mode"] = mode
    return body
