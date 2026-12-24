"""calibration.py — MOD-03: valores por defecto de selección de modelo CALIBRADOS con mediciones reales de un equipo concreto.

`scripts/mod03_calibrar.py` lee los resultados de `eval/results/` (o el JSON del notebook de mediciones que genera la persona) y escribe
`config/models_default_calibrated.json`. Este módulo solo LEE ese archivo y lo cruza con el equipo actual:
  · un resultado vale únicamente para el equipo medido (huella `hw_key` = CPU + RAM); en otro equipo se ignora y se usa la tabla de
    `config/models_default.yaml` (hipótesis) sin generalizar;
  · no contiene ningún modelo ni cifra de memoria escritos en código: todo viene de los datos.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from app.platform_support.paths import bundle_config

RAIZ = bundle_config().parent
CALIBRATED = RAIZ / "config" / "models_default_calibrated.json"
CRITERIA = RAIZ / "config" / "mod03_criterios.json"


def hw_key(cpu: str | None, ram_gb: float | None) -> str:
    """Huella estable del equipo: CPU normalizada (minúsculas, sin 'cpu @ x GHz', espacios colapsados) + RAM redondeada al GB."""
    c = re.sub(r"\s+", " ", re.sub(r"\(.*?\)|@.*$", "", str(cpu or ""))).strip().lower()
    return hashlib.sha256(f"{c}|{round(float(ram_gb or 0))}".encode()).hexdigest()[:12]


def load(path: Path = CALIBRATED) -> dict:
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def lookup(machine_key: str | None, profile: str = "agente", calibrated: dict | None = None) -> dict | None:
    """Entrada calibrada para ESTE equipo y perfil (`chat` | `agente`), o None. Nunca se usa la de otro equipo."""
    if not machine_key:
        return None
    for m in (calibrated if calibrated is not None else load()).get("machines", []):
        if m.get("machine", {}).get("key") == machine_key:
            rec = (m.get("recommended") or {}).get(profile)
            if rec and rec.get("model"):
                return {**rec, "machine_key": machine_key, "evidence": m.get("evidence", []), "budget_gb": m.get("budget_gb")}
    return None
