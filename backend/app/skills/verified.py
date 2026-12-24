"""skills/verified.py — sello `verified` de una skill (1.2). Única fuente: aquí se decide y aquí se lee.

El sello NO se declara en el SKILL.md (cualquiera podría escribirlo): lo concede `andromeda skill ablate <skill> --record` cuando un
modelo REAL lo hace mejor con la skill que sin ella (reglas en `ablate.verdict`). Queda ligado al SHA-256 de TODOS los archivos de la
skill: si cambia una coma del cuerpo, de un script o de los casos, deja de valer y hay que volver a medir.

Registros: <datos>/skills_verified.json (lo que mide cada persona) y config/skills/VERIFICADAS.json (lo que viaja con el producto; solo
vale para skills que están dentro de config/, nunca para una importada con el mismo nombre).
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path

CONFIG = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[3])) / "config"
CATALOG_FILE = CONFIG / "skills" / "VERIFICADAS.json"
_IGNORE = ("__pycache__", ".DS_Store")


def digest(folder: Path) -> str:
    """Huella del contenido completo de la skill (rutas + hashes), estable entre sistemas."""
    from app.skills import spec
    h = hashlib.sha256()
    for rel in spec.list_files(Path(folder)):
        if any(x in rel for x in _IGNORE):
            continue
        h.update(rel.encode("utf-8") + b"\0" + hashlib.sha256((Path(folder) / rel).read_bytes()).digest())
    return h.hexdigest()


def user_file() -> Path:
    from app.platform_support import paths
    return paths.data_dir() / "skills_verified.json"


def _read(p: Path) -> dict:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def record_for(skill_id: str, folder: Path) -> dict | None:
    """Registro vigente para ESTE contenido, o None."""
    folder = Path(folder)
    fuentes = [_read(user_file())]
    if CONFIG.resolve() in folder.resolve().parents:
        fuentes.append(_read(CATALOG_FILE))
    regs = [r for f in fuentes if isinstance(r := f.get(skill_id), dict) and r.get("verified") is True and r.get("model_real") is True]
    if not regs:
        return None                                      # lo habitual: sin registro no se lee ni un archivo de la skill
    try:
        actual = digest(folder)
    except OSError:
        return None
    return next((r for r in regs if r.get("digest") == actual), None)


def is_verified(skill_id: str, folder: Path) -> bool:
    return record_for(skill_id, folder) is not None


def record(skill_id: str, folder: Path, result: dict, *, catalog: bool = False) -> dict:
    """Guarda el resultado de `ablate`. Un resultado sin modelo real o que no mejora se guarda con verified=False y retira el sello."""
    from app.platform_support.fsutil import atomic_write_text
    p = CATALOG_FILE if catalog else user_file()
    d = _read(p)
    row = {"verified": bool(result["verdict"]["verified"] and result["model_real"]), "model_real": bool(result["model_real"]),
           "model": result["model"], "digest": digest(folder), "date": time.strftime("%Y-%m-%d"),
           "with": result["arms"]["with"], "without": result["arms"]["without"], "reasons": result["verdict"]["reasons"]}
    d[skill_id] = row
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(p, json.dumps(d, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
    return row
