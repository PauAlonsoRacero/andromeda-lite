"""context/report.py — Informe de composición del contexto por capa (HAR-02).

Un informe COMPARABLE entre peticiones y modelos: siempre las mismas capas, en el mismo orden, con tokens estimados,
tope del presupuesto (core/budget.py · config/budget.yaml), si la capa se recortó y la fracción de num_ctx.

Capas: instrucciones (sistema + estilo + avisos) · skills · memoria · rag · web · herramientas (esquemas que se
inyectan en el sistema) · historial. Más `respuesta` (reserva) y `libre`.

«Sin truncar silenciosamente»: toda capa recortada lleva `trimmed: true` y el informe un `trimmed` con la lista, que la
interfaz enseña junto al medidor.

Las herramientas no pasan por PromptParts (van en el system prompt del ejecutor): el ejecutor apunta su tamaño con
`note_tools_text()` en un ContextVar de la petición y el informe lo recoge.
"""
from __future__ import annotations

import contextvars

LAYERS = ("instrucciones", "skills", "memoria", "rag", "web", "herramientas", "historial")
_CASCADE_TO_LAYER = {"sistema": "instrucciones", "skill": "skills", "memoria": "memoria", "rag": "rag", "web": "web",
                     "historial": "historial", "herramientas": "herramientas"}
_TOOLS_TEXT: contextvars.ContextVar[str] = contextvars.ContextVar("andromeda_tools_text", default="")


def note_tools_text(text: str) -> None:
    """Lo llama el ejecutor con el texto de herramientas que inyecta en el system prompt."""
    try:
        _TOOLS_TEXT.set(text or "")
    except Exception:                                       # noqa: BLE001
        pass


def build(cascade: dict | None, *, model: str = "", num_ctx: int | None = None, tools_text: str | None = None) -> dict:
    from app.core.budget import estimate, load_pct
    cascade = cascade or {}
    num_ctx = int(num_ctx or cascade.get("num_ctx") or 0)
    pct = load_pct()
    por = {b: dict(v) for b, v in ((_CASCADE_TO_LAYER.get(x.get("bloque")), x) for x in cascade.get("bloques", [])) if b}
    herr = tools_text if tools_text is not None else _TOOLS_TEXT.get()
    if herr and "herramientas" not in por:
        por["herramientas"] = {"usado": estimate(herr, model), "presupuesto": int(num_ctx * pct.get("herramientas", 0)) or None,
                               "recortado": False, "externo": True}
    capas = []
    for nombre in LAYERS:
        x = por.get(nombre) or {}
        tok = int(x.get("usado") or 0)
        capas.append({"layer": nombre, "tokens": tok, "budget": x.get("presupuesto"), "trimmed": bool(x.get("recortado")),
                      "external": bool(x.get("externo")), "fraction": round(tok / num_ctx, 4) if num_ctx else None})
    usado = sum(c["tokens"] for c in capas)
    reserva = int(num_ctx * pct.get("respuesta", 0.18)) if num_ctx else 0
    return {"version": 1, "model": model, "num_ctx": num_ctx or None, "layers": capas, "used": usado, "reserve": reserva,
            "free": max(0, num_ctx - usado - reserva) if num_ctx else None,
            "trimmed": [c["layer"] for c in capas if c["trimmed"]], "estimator": "core.budget.estimate (calibrado)"}
