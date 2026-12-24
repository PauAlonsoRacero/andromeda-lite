"""core/power_tiers.py — UX-012: restricción nivel de Potencia → tiers de modelo (config/power_tiers.yaml).

`check(level, tier, ...)` decide si un modelo de `tier` puede ocupar el nivel `level`, y por qué no: tier no permitido,
le falta una capacidad pedida (herramientas, visión, contexto) o no cabe en la memoria disponible. Lo usan la API (422 con
`reason`) y la interfaz (para filtrar candidatos). Sin YAML legible se usan los valores por defecto del maestro (§10.1b).
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from app.platform_support.fastyaml import safe_load

DEFAULT = {"low": [1], "mid": [1, 2], "high": [3, 4], "ultra": [4]}
LEVELS = ("low", "mid", "high", "ultra")
_RUTA = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[3])) / "config" / "power_tiers.yaml"


def load(path: Path | None = None) -> dict[str, list[int]]:
    try:
        data = safe_load((path or _RUTA).read_text(encoding="utf-8")) or {}
        lv = data.get("levels") or {}
        out = {k: sorted({int(x) for x in (lv.get(k) or [])}) for k in LEVELS}
        return out if all(out.values()) else dict(DEFAULT)
    except Exception:                                   # noqa: BLE001 — config ausente o rota: valores del maestro
        return dict(DEFAULT)


@dataclass(frozen=True)
class Verdict:
    ok: bool
    reason: str = ""          # clave estable para la interfaz: tier, capability:<x>, memory, level


def check(level: str, tier: int, *, needs: tuple[str, ...] = (), caps: tuple[str, ...] = (),
          vram_required_gb: float | None = None, vram_free_gb: float | None = None,
          table: dict[str, list[int]] | None = None) -> Verdict:
    table = table or load()
    if level not in table:
        return Verdict(False, "level")
    if int(tier) not in table[level]:
        return Verdict(False, "tier")
    for c in needs:
        if c not in caps:
            return Verdict(False, f"capability:{c}")
    if vram_required_gb is not None and vram_free_gb is not None and vram_required_gb > vram_free_gb:
        return Verdict(False, "memory")
    return Verdict(True)


def candidates(level: str, models: list[dict], table: dict[str, list[int]] | None = None) -> list[dict]:
    """Modelos (dicts con `tier`) que el nivel admite, para que la interfaz no ofrezca los demás."""
    table = table or load()
    return [m for m in models if int(m.get("tier", 0)) in table.get(level, [])]
