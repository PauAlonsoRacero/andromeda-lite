"""Carga de suites (YAML / JSONL) e importadores de los bancos existentes sin reescribirlos."""
from __future__ import annotations

import json
from pathlib import Path

import yaml

from .core import Task

RAIZ = Path(__file__).resolve().parents[2]
SUITES_DIR = Path(__file__).parent / "suites"


def load_file(path: Path) -> list[Task]:
    nombre = path.stem
    if path.suffix in (".yaml", ".yml"):
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        nombre = data.get("suite", nombre)
        items = data.get("tasks", [])
    else:
        items = [json.loads(linea) for linea in path.read_text(encoding="utf-8").splitlines() if linea.strip()]
    return [Task.from_dict(d, nombre) for d in items]


def import_golden_set(path: Path = RAIZ / "eval" / "golden_set.jsonl") -> list[Task]:
    """golden_set.jsonl ({id, category, prompt, criteria}) → suite «calidad» con juez de modelo (rúbrica = criteria)."""
    out = []
    for linea in path.read_text(encoding="utf-8").splitlines():
        if linea.strip():
            d = json.loads(linea)
            out.append(Task.from_dict({"id": d["id"], "suite": "calidad", "prompt": d["prompt"], "tags": [d.get("category", "")],
                                       "origen": "sintético", "graders": [{"tipo": "model", "rubrica": d["criteria"]}]}))
    return out


def import_cli_suite(path: Path) -> list[Task]:
    """Baterías de `andromeda eval` ({name, tasks:[{id, kind, prompt, checks}]}) → graders de código equivalentes."""
    data = json.loads(path.read_text(encoding="utf-8"))
    mapa = {"contains": "text_contains", "not_contains": "text_not_contains"}
    out = []
    for t in data["tasks"]:
        checks = [{mapa.get(k, k): v} for c in t["checks"] for k, v in c.items()]
        out.append(Task.from_dict({"id": t["id"], "suite": data.get("name", path.stem), "prompt": t["prompt"],
                                   "kind": t.get("kind", "chat"), "graders": [{"tipo": "code", "checks": checks}]}))
    return out


def import_incidents(path: Path) -> list[Task]:
    """Incidentes exportados (P52): JSONL de tareas con origen=incidente."""
    return [Task.from_dict({**json.loads(linea), "origen": "incidente"}, "incidentes")
            for linea in path.read_text(encoding="utf-8").splitlines() if linea.strip()]


def load_suites(nombres: list[str]) -> list[Task]:
    tareas: list[Task] = []
    for n in nombres:
        if n == "calidad-golden":
            tareas += import_golden_set()
            continue
        p = Path(n)
        if not p.exists():
            p = next((q for q in (SUITES_DIR / f"{n}.yaml", SUITES_DIR / f"{n}.jsonl") if q.exists()), None)
            if p is None:
                disponibles = sorted({q.stem for q in SUITES_DIR.glob("*.*")} | {"calidad-golden"})
                raise ValueError(f"suite desconocida «{n}». Disponibles: {', '.join(disponibles)}")
        tareas += load_file(p)
    ids = [t.id for t in tareas]
    dup = {i for i in ids if ids.count(i) > 1}
    if dup:
        raise ValueError(f"ids de tarea repetidos entre suites: {sorted(dup)}")
    return tareas
