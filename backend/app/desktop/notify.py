"""notify.py — PMN-024: política de notificaciones del SO como PROYECCIÓN de eventos verificados.

· Texto genérico (claves i18n `pmn.notif_*`): nunca prompt, ruta, nombre de proyecto ni secretos en pantalla bloqueada.
· Solo hitos: bloqueo/aprobación pendiente, error, final largo. Nunca tokens ni progreso. Agrupa por proyecto (antirruido).
· NUNCA hay acción «Aprobar»: la notificación solo lleva a `open_run`; la aprobación se hace dentro de la app.
· Sin permiso, DND, incógnito o mirando ya ese run → no hay notificación del SO (puede haber aviso en la app).
· Soporte de toast en Windows solo si la app tiene identidad empaquetada (AppUserModelID); no se afirma.
NO probado: UNUserNotificationCenter / toasts reales, lock screen, DND real.
"""
from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass

KINDS = {"blocked": "pmn.notif_blocked", "approval_needed": "pmn.notif_approval", "error": "pmn.notif_error",
         "done_long": "pmn.notif_done"}
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
LONG_RUN_S = 60.0
MIN_GAP_S = 30.0


@dataclass(frozen=True)
class Plan:
    titleKey: str
    bodyKey: str
    group: str            # id de agrupación (hash opaco por proyecto, no el nombre)
    open_target: dict     # {"route":"run","run_id":...}; nunca una acción que ejecute algo
    actions: tuple = ()   # siempre vacío: no hay botones de aprobar


def toast_supported(platform: str, packaged_identity: bool = False) -> bool:
    return platform == "darwin" or (platform == "win32" and packaged_identity)


class Throttle:
    def __init__(self, clock=time.monotonic, min_gap: float = MIN_GAP_S):
        self.clock, self.min_gap, self._last = clock, min_gap, {}

    def allow(self, group: str) -> bool:
        now = self.clock()
        last = self._last.get(group)
        if last is not None and now - last < self.min_gap:
            return False
        self._last[group] = now
        return True


def plan(event: dict, *, permission: str, supported: bool, dnd: bool = False, incognito: bool = False,
         viewing_run_id: str | None = None, throttle: Throttle | None = None):
    """Devuelve `Plan` o None (y el motivo en `why_not`). Un evento con campos extra se ignora salvo los conocidos."""
    kind, run_id, proj = event.get("kind"), event.get("run_id"), str(event.get("project_id") or "")
    if kind not in KINDS or not isinstance(run_id, str) or not _ID_RE.match(run_id):
        return None
    if kind == "done_long" and float(event.get("duration_s") or 0) < LONG_RUN_S:
        return None
    if not supported or permission != "granted" or dnd or incognito or run_id == viewing_run_id:
        return None
    group = "p" + hashlib.sha256(("andromeda-notif|" + proj).encode()).hexdigest()[:8]
    if throttle is not None and not throttle.allow(group + kind):
        return None
    return Plan(KINDS[kind], "pmn.notif_body_generic", group, {"route": "run", "run_id": run_id})


def resolve_click(target: dict, run_exists) -> dict:
    """Clic en la notificación: reabre el run si existe; si no, «no disponible». Nunca aprueba ni ejecuta."""
    if not isinstance(target, dict) or target.get("route") != "run" or not _ID_RE.match(str(target.get("run_id") or "")):
        return {"result": "ignored"}
    return {"result": "open_run", "run_id": target["run_id"]} if run_exists(target["run_id"]) else {"result": "unavailable"}
