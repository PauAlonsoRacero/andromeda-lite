"""core/capabilities.py — capacidades REALES por modelo (P22): lo declarado (/api/show) + lo medido (sondas).

Orden de confianza para decidir si un modelo usa herramientas:
  1. medido: perfil de la sonda (`model_profiles.json`): `tools_rating == "fiable"` → verificadas;
  2. declarado: `/api/show` dice `tools` (se usa, pero NO cuenta como verificado);
  3. heurística por nombre (`model_catalog.supports_tools`): último recurso, con aviso en el diagnóstico.
Lo que no se sabe queda como desconocido (None): nunca se da por bueno.
"""
from __future__ import annotations

from app.platform_support import paths as _paths
import os
from pathlib import Path


def _profiles_path() -> Path:
    return _paths.data_dir() / "model_profiles.json"


def measured(model: str) -> dict | None:
    from app.providers.tool_reliability import ProfileStore
    return ProfileStore(_profiles_path()).get(model)


def tools_ok(model: str) -> tuple[bool, str]:
    """(¿usar herramientas?, origen: medido | heuristica)."""
    p = measured(model)
    if p is not None:
        return p.get("tools_rating") in ("fiable", "irregular"), "medido"
    from app.models.catalog import supports_tools
    ok = supports_tools(model)
    try:
        from app.observability import diagnostics as diag
        diag.log("modelos", f"«{model}» sin sonda de herramientas: se decide por el nombre (heurística)",
                 detail="Ajustes → Modelos → Probar herramientas", level="warn")
    except Exception:                                   # noqa: BLE001
        pass
    return ok, "heuristica"


def summary(model: str) -> dict:
    """Para la interfaz de Modelos: distintivo «herramientas verificadas» y resultados de las sondas, con fecha."""
    p = measured(model) or {}
    return {"model": model, "tools_verified": p.get("tools_rating") == "fiable", "tools_rating": p.get("tools_rating"),
            "json_ok": p.get("json_ok"), "vision_ok": p.get("vision_ok"), "no_call_ok": p.get("no_call_ok"),
            "recommended_mode": p.get("recommended_mode"), "tested_at": p.get("tested_at"),
            "source": "medido" if p else "sin medir"}
