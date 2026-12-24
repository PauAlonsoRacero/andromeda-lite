"""continuation.py — HAR-03: presupuesto por perfil y estado para «continuar» cuando el bucle se corta por un límite.

Los números son HIPÓTESIS (como el resto de budget.py): salen de tareas típicas de cada perfil y se pueden cambiar por variable de
entorno (`ANDROMEDA_BUDGET_<PERFIL>_ROUNDS` / `_SECONDS`). Si el perfil no está en la tabla, vale el presupuesto de siempre.
Al cortar por rondas, tokens o tiempo se entrega un estado pequeño (plan hecho/pendiente y archivos tocados) y un mensaje listo para
continuar sin repetir lo hecho. Solo metadatos y los textos del plan que el propio agente escribió: nunca contenido de archivos.
"""
from __future__ import annotations

import os

from app.agent import budget

# perfil → (rondas, segundos). resumir/informe leen poco; refactor toca muchos archivos.
PROFILE_BUDGET = {"resumir": (10, 600.0), "informe": (15, 900.0), "refactor": (40, 3600.0)}
DEFAULT_SECONDS = 1800.0
LIMIT_REASONS = ("rounds", "tokens", "time")


def _num(name: str, default: float) -> float:
    try:
        v = float(os.environ.get(name, "").strip())
        return v if v > 0 else default
    except ValueError:
        return default


def task_budget(kind: str = "chat", profile: str | None = None) -> dict:
    """{rounds, seconds, source}: por perfil si lo hay; si no, el máximo de pasos del modo y el tiempo por defecto."""
    if profile in PROFILE_BUDGET:
        r, s = PROFILE_BUDGET[profile]
        p = profile.upper()
        return {"rounds": max(1, int(_num(f"ANDROMEDA_BUDGET_{p}_ROUNDS", r))), "seconds": _num(f"ANDROMEDA_BUDGET_{p}_SECONDS", s),
                "tokens": budget.mode_profile(kind)["tokens"], "source": "profile"}
    mp = budget.mode_profile(kind)                                     # HAR-A01: perfil del modo (chat/code/studio)
    return {"rounds": mp["rounds"], "seconds": mp["seconds"], "tokens": mp["tokens"], "source": "default"}


def continuation(reason: str, plan: list[dict] | None, touched: list[str] | None, rounds: int) -> dict | None:
    """Estado para continuar, o None si el corte no fue por un límite (bucle, errores, denegaciones: ahí «continuar» no ayuda)."""
    if reason not in LIMIT_REASONS:
        return None
    plan = plan or []
    hechos = [i for i in plan if i.get("status") == "done"]
    pend = [i["text"] for i in plan if i.get("status") != "done"]
    vistos: list[str] = []
    for p in touched or []:
        if p not in vistos:
            vistos.append(p)
    if plan:
        cuerpo = (f"Continúa la tarea donde la dejaste: llevas {len(hechos)} de {len(plan)} pasos del plan. Pendiente: "
                  + "; ".join(pend[:8]) + ". No repitas lo ya hecho")
    else:
        cuerpo = "Continúa la tarea donde la dejaste y no repitas lo ya hecho"
    if vistos:
        cuerpo += f" (archivos tocados hasta ahora: {', '.join(vistos[:10])})"
    return {"reason": reason, "rounds": rounds, "done": len(hechos), "total": len(plan), "pending": pend, "touched": vistos[:20], "prompt": cuerpo + "."}
