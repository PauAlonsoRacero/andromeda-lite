"""contract.py — contrato de entrada del router v2 y modo sombra (AME-010).

`decide_power` (v1) solo recibía prompt, nivel y tope de hardware. Aquí se define lo que v2 necesita de verdad: ids REALES
de modelo por nivel, una INSTANTÁNEA de capacidades (una lectura por modelo, congelada para toda la decisión), imágenes,
herramientas, modelo cargado, historial y presupuesto de contexto. El modo sombra ejecuta v2 UNA vez (es determinista, sin
inferencia ni juez) junto a v1 y registra qué decidiría y qué campos faltaban; no cambia el resultado.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Callable

SHADOW: deque = deque(maxlen=200)          # últimos registros sombra (en memoria; nada se escribe a disco)


@dataclass
class RoutingContext:
    model_by_level: dict[str, str] = field(default_factory=dict)       # ids reales, no {lv: lv}
    caps: Callable[[str], dict] | None = None
    images: int = 0
    needs_tools: bool = False
    loaded_model: str | None = None
    history: list | None = None
    min_level: str | None = None
    tool_schema_tokens: int = 0
    reserved_output: int = 0

    def missing(self) -> list[str]:
        """Campos que el llamador no aportó (lo que v2 habría necesitado). Se registra en sombra."""
        m = []
        if not self.model_by_level:
            m.append("model_by_level")
        if self.caps is None:
            m.append("caps")
        if self.loaded_model is None:
            m.append("loaded_model")
        if self.history is None:
            m.append("history")
        return m


def snapshot_caps(model_by_level: dict[str, str], caps_fn: Callable[[str], dict]) -> Callable[[str], dict]:
    """Congela las capacidades de cada modelo UNA vez; un fallo del proveedor se trata como «desconocido» (no cumple)."""
    snap: dict[str, dict] = {}
    for m in set(model_by_level.values()):
        try:
            snap[m] = dict(caps_fn(m) or {})
        except Exception:                                   # noqa: BLE001
            snap[m] = {}
    return lambda m: snap.get(m, {})


def record_shadow(prompt_len: int, v1_level: str, v2_decision, ctx: RoutingContext, error: str | None = None) -> dict:
    nv = getattr(v2_decision, "no_viable", None)
    e = {"prompt_chars": prompt_len, "v1": v1_level, "v2": getattr(v2_decision, "level", None),
         "agree": getattr(v2_decision, "level", None) == v1_level, "v2_reason": getattr(v2_decision, "reason", ""),
         "no_viable": nv.to_dict() if nv else None, "missing_fields": ctx.missing(),
         "images": ctx.images, "needs_tools": ctx.needs_tools, "history_turns": len(ctx.history or []), "error": error}
    SHADOW.append(e)
    return e
