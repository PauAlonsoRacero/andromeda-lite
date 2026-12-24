"""plan.py — plan/lista de tareas por conversación, FUERA de la ventana (§4.3-8).

El modelo lo mantiene con `update_plan`; se guarda en el directorio de datos y se reinyecta pequeño en cada ronda del
bucle (y tras compactar), así un modelo con poco contexto no pierde el hilo. En incógnito vive solo en memoria.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from pathlib import Path

from app.execution.tools import Tool, ToolContext, ToolError, ToolRegistry, _obj, _str

STATUSES = ("pending", "in_progress", "done")
MAX_ITEMS, MAX_TEXT, MAX_EVID = 12, 120, 160


def done_needs_evidence() -> bool:
    """15.4 — APAGADO por defecto (ANDROMEDA_PLAN_DONE=1). Puerta: medir antes cuántos `done` actuales no llevan evidencia (panel de salud)."""
    return os.environ.get("ANDROMEDA_PLAN_DONE", "").strip().lower() in ("1", "true", "yes", "on")
_MARK = {"pending": "[ ]", "in_progress": "[~]", "done": "[x]"}


def _safe(conv: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", conv or "agent")[:80] or "agent"


class PlanStore:
    def __init__(self, directory: str | Path | None):
        self.dir = Path(directory) if directory else None
        self._mem: dict[str, list[dict]] = {}
        self._lock = threading.RLock()

    def _file(self, conv: str) -> Path | None:
        return self.dir / f"{_safe(conv)}.json" if self.dir else None

    def get(self, conv: str) -> list[dict]:
        with self._lock:
            f = self._file(conv)
            if f is None:
                return list(self._mem.get(conv, []))
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                return data if isinstance(data, list) else []
            except (OSError, ValueError):
                return []

    def set(self, conv: str, items: list[dict]) -> None:
        with self._lock:
            f = self._file(conv)
            if f is None:
                self._mem[conv] = list(items)
                return
            f.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=f.parent, suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(items, fh, ensure_ascii=False)
                os.replace(tmp, f)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)

    def clear(self, conv: str) -> None:
        with self._lock:
            f = self._file(conv)
            if f is None:
                self._mem.pop(conv, None)
            elif f.exists():
                f.unlink()

    def render(self, conv: str) -> str:
        items = self.get(conv)
        if not items:
            return ""
        hechos = sum(1 for i in items if i["status"] == "done")
        def _l(i):
            extra = f" (hecho cuando: {i['done_when']})" if i.get("done_when") and i["status"] != "done" else ""
            return f"{_MARK[i['status']]} {i['text']}{extra}"
        return f"Plan vigente ({hechos}/{len(items)} hechos):\n" + "\n".join(_l(i) for i in items)


def validate_items(raw) -> list[dict]:
    if not isinstance(raw, list) or not raw:
        raise ToolError("«items» debe ser una lista no vacía de {text, status}")
    if len(raw) > MAX_ITEMS:
        raise ToolError(f"máximo {MAX_ITEMS} pasos: agrupa los menores")
    out = []
    for n, it in enumerate(raw, 1):
        if isinstance(it, str):
            it = {"text": it}
        if not isinstance(it, dict):
            raise ToolError(f"paso {n}: debe ser un objeto {{text, status}}")
        text = " ".join(str(it.get("text") or "").split())
        status = str(it.get("status") or "pending").lower()
        if not text:
            raise ToolError(f"paso {n}: «text» vacío")
        if status not in STATUSES:
            raise ToolError(f"paso {n}: status «{status}» no válido (usa {', '.join(STATUSES)})")
        item = {"text": text[:MAX_TEXT], "status": status}
        dw = " ".join(str(it.get("done_when") or it.get("hecho_cuando") or "").split())       # 15.4: opcional; los planes antiguos no lo llevan
        ev = " ".join(str(it.get("evidence") or it.get("evidencia") or "").split())
        if dw:
            item["done_when"] = dw[:MAX_TEXT]
        if ev:
            item["evidence"] = ev[:MAX_EVID]
        out.append(item)
    if sum(1 for i in out if i["status"] == "in_progress") > 1:
        raise ToolError("solo un paso puede estar en curso (in_progress) a la vez")
    return out


def reopen_without_evidence(prev: list[dict], items: list[dict]) -> tuple[list[dict], list[str]]:
    """15.4: un paso con `done_when` que pasa a `done` sin `evidence` vuelve a in_progress (o pending si ya hay uno en curso).
    Los pasos sin `done_when` y los ya cerrados antes no se tocan: compatible con planes antiguos. Pura y probada."""
    antes = {i["text"]: i["status"] for i in prev or []}
    out, avisos = [], []
    en_curso = any(i["status"] == "in_progress" for i in items)
    for it in items:
        if it["status"] == "done" and antes.get(it["text"]) != "done" and it.get("done_when") and not it.get("evidence"):
            nuevo = dict(it)
            nuevo["status"] = "pending" if en_curso else "in_progress"
            en_curso = True
            out.append(nuevo)
            avisos.append(f"«{it['text']}» sigue abierto: indica la evidencia de «{it['done_when']}» (ruta creada, prueba pasada o salida citada) en «evidence».")
        else:
            out.append(it)
    return out, avisos


def register_plan_tools(reg: ToolRegistry) -> None:
    def _update(ctx: ToolContext, a: dict) -> str:
        store: PlanStore | None = ctx.extra.get("plan_store")
        if store is None:
            raise ToolError("el plan no está disponible en esta sesión")
        items = validate_items(a.get("items"))
        conv = str(ctx.extra.get("conv_id") or "agent")
        avisos: list[str] = []
        if done_needs_evidence():
            items, avisos = reopen_without_evidence(store.get(conv), items)
        store.set(conv, items)
        msg = f"Plan guardado ({sum(1 for i in items if i['status'] == 'done')}/{len(items)} hechos)."
        return msg + ("\n" + "\n".join(avisos) if avisos else "")

    reg.register(Tool(
        "update_plan",
        "Guarda tu plan de trabajo (lista de pasos) para tareas largas. Sustituye la lista entera cada vez. "
        "Estados: pending, in_progress (solo uno), done. El plan se te recuerda en cada turno.",
        _obj({"items": {"type": "array", "description": "Pasos en orden", "items": _obj(
            {"text": _str("Paso, breve"), "status": {"type": "string", "enum": list(STATUSES)},
             "done_when": _str("Opcional: cómo se sabrá que está hecho (comprobable)"), "evidence": _str("Opcional: prueba de que está hecho")}, ["text"])}}, ["items"]),
        _update, read_only=True, category="plan"))
