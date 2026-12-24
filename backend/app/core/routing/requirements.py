"""requirements.py — reglas DURAS desde capacidades (P23): ningún nivel sin la capacidad requerida, nunca."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from .features import Features


@dataclass
class NoViable:
    """AME-011: resultado tipado cuando hardware ∩ capacidad ∩ suelo es vacío. Nunca se devuelve un nivel inválido."""
    reasons: list[str] = field(default_factory=list)
    hardware_max_level: str | None = None
    min_level: str | None = None
    needed_tokens: int = 0
    kind: str = "no_viable"

    def to_dict(self) -> dict:
        return {"kind": self.kind, "reasons": list(self.reasons), "hardware_max_level": self.hardware_max_level,
                "min_level": self.min_level, "needed_tokens": self.needed_tokens}


def eligible(model_by_level: dict[str, str], f: Features, caps: Callable[[str], dict], *,
             needed_tokens: int | None = None, reserved_output: int = 0) -> tuple[dict[str, str], list[str]]:
    """Filtra {nivel: modelo}. `caps(modelo)` → {"vision": bool|None, "tools": bool|None, "ctx_max": int|None}.
    Desconocido (None) NO cumple un requisito duro. Devuelve (elegibles, motivos).
    Contexto (AME-011): `needed_tokens` = prompt+historial+esquemas de herramientas (+ `reserved_output`); si no se pasa,
    solo el prompt como antes. Con salida reservada el tope es el contexto completo; sin ella, conserva el margen del 80 %."""
    ok, motivos = {}, []
    need = f.tokens if needed_tokens is None else int(needed_tokens)
    need += int(reserved_output or 0)
    for lvl, model in model_by_level.items():
        c = caps(model) or {}
        if f.has_image and c.get("vision") is not True:
            motivos.append(f"{lvl}: {model} sin visión verificada")
            continue
        if f.needs_tools and c.get("tools") is not True:
            motivos.append(f"{lvl}: {model} sin herramientas verificadas")
            continue
        ctx = c.get("ctx_max")
        limite = int(ctx) if (ctx and reserved_output) else int(ctx * 0.8) if ctx else None
        if limite and need > limite:
            motivos.append(f"{lvl}: {model} contexto insuficiente ({ctx}, necesita ~{need})")
            continue
        ok[lvl] = model
    return ok, motivos
