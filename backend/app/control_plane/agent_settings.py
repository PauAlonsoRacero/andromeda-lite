"""agent_settings.py — cómo trabaja el equipo de agentes de Andromeda Code: qué modelo usa cada papel, y si un cambio grande pide el visto bueno.

Lo elige la persona en la interfaz y vale para todas sus carpetas e hilos. Un proyecto no puede tocarlo: mandar el código a otro modelo, y más a uno en
la nube, es decisión suya. Sin nada elegido, todos usan el modelo de la conversación. En local sigue habiendo un solo modelo cargado: cambiar
de papel descarga uno y carga otro, así que compensa cuando la diferencia entre ellos es grande.
"""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from pathlib import Path

from app.data.thread_data import ThreadData

log = logging.getLogger("andromeda.agents")
KEY = "agents"
SLOTS = ("plan", "review", "execute", "explore")
_BY_NAME = {"planificador": "plan", "revisor": "review", "investigador": "explore"}


def load(data: ThreadData) -> dict:
    raw = data.setting(KEY, {})
    raw = raw if isinstance(raw, dict) else {}
    models = raw.get("models") if isinstance(raw.get("models"), dict) else {}
    return {"models": {s: str(models.get(s) or "") for s in SLOTS}, "plan_gate": raw.get("plan_gate") is True, "check_pages": raw.get("check_pages", True) is not False}


def save(data: ThreadData, change: dict, installed: list[str] | None) -> dict:
    """Cambia solo lo que viene. ValueError si algo no vale. Con `installed` None (Ollama parado) no se puede comprobar y no se guarda un modelo."""
    now = load(data)
    models = change.get("models", {})
    if not isinstance(models, dict) or set(models) - set(SLOTS) or not all(isinstance(m, str) for m in models.values()):
        raise ValueError("models")
    from app.providers.single_model import is_embedding
    for m in filter(None, models.values()):
        if installed is None or m not in installed or is_embedding(m):
            raise ValueError("model")
    now["models"].update(models)
    for k in ("plan_gate", "check_pages"):
        if k in change:
            if not isinstance(change[k], bool):
                raise ValueError(k)
            now[k] = change[k]
    data.set_setting(KEY, now)
    return now


def slot_of(spec) -> str:
    """Papel de un agente. Los de archivo se guían por lo que declaran."""
    if spec.name in _BY_NAME:
        return _BY_NAME[spec.name]
    if spec.supervised or spec.writes:
        return "execute"
    return "review" if spec.role in ("reviewer", "verifier") and spec.source == "builtin" and spec.scope == "code" else \
        "plan" if spec.model_level == "strong" else "explore"


async def chats(models: dict[str, str], main: str, make: Callable[[str], Awaitable[tuple]], installed: list[str] | None) -> dict[str, tuple]:
    """{papel: (chat, modelo, modo de herramientas, num_ctx)} de los papeles con un modelo propio. Uno que ya no está instalado se salta."""
    made: dict[str, tuple] = {}
    out: dict[str, tuple] = {}
    for slot, m in models.items():
        if not m or m == main or (installed is not None and m not in installed):
            continue
        try:
            if m not in made:
                made[m] = await make(m)
            out[slot] = made[m]
        except Exception as exc:                                  # noqa: BLE001 — sin datos de ese modelo, ese papel usa el de la conversación
            log.warning("el modelo %s no se puede usar para %s: %s", m, slot, exc)
    return out


def dev_servers(root: Path) -> list[int]:
    """Puertos que ya responden de los servidores que el agente dejó en marcha dentro de esta carpeta."""
    from app.execution import background as bg
    root = Path(root).resolve()
    rows = [p for p in bg.listing() if p.get("alive") and p.get("port")]
    return [p["port"] for p in rows if (c := Path(str(p.get("cwd") or "/")).resolve()) and (c == root or root in c.parents) and bg.port_open(p["port"])]
