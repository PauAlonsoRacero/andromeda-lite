"""project_agents.py — agentes que trae el proyecto (`.andromeda/agents/*.md`) y visto bueno de la persona.

Encima de `subagent_files` (formato, carpeta de confianza, no sustituyen a los integrados): un perfil que pide más que leer (trabajar en una copia, otras
herramientas o un modelo distinto del rápido) espera a que la persona apruebe la huella de ESE archivo; si cambia, se vuelve a pedir. Aprobar no concede
permisos: el agente sigue teniendo como mucho las herramientas de la tarea y cada acción se decide como siempre.
Las aprobaciones viven en los datos de la app, fuera del repositorio.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

PROJECT_MAX = 10
_FILE = "project_agents_approved.json"
READ_ONLY = frozenset({"list_dir", "find_files", "search_files", "grep", "read_file", "read_image", "check_page"})


def needs_approval(spec) -> list[str]:
    """Qué pide de más (vacío = solo lee)."""
    why = ["writes"] if spec.writes else []
    why += [f"tool:{t}" for t in sorted(set(spec.tools) - READ_ONLY)[:8]]
    return why + ([f"model:{spec.model_level}"] if spec.model_level != "fast" else [])


def _file(root: Path, name: str) -> Path:
    return Path(root) / ".andromeda" / "agents" / f"{name}.md"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load(data_dir: Path) -> dict:
    try:
        d = json.loads((Path(data_dir) / _FILE).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def approve(data_dir: Path, root: Path, name: str, sha: str) -> dict:
    """Aprueba lo que se enseñó: si el archivo cambió desde entonces, ValueError."""
    from app.core.fsutil import atomic_write_json
    f = _file(root, name)
    if Path(name).name != name or f.is_symlink() or not f.is_file():
        raise FileNotFoundError(name)
    if _sha(f) != sha:
        raise ValueError("el archivo cambió")
    d = _load(data_dir)
    mine = d.setdefault(str(Path(root).resolve()), {})
    mine[name] = sha
    atomic_write_json(Path(data_dir) / _FILE, d)
    return mine


def gate(root: Path, data_dir: Path | None, specs: dict) -> tuple[dict, list[dict], list[dict]]:
    """(admitidos, pendientes de aprobar, avisos)."""
    ok, pending, warns = {}, [], []
    known = _load(data_dir).get(str(Path(root).resolve())) if data_dir is not None else None
    known = known if isinstance(known, dict) else {}
    for i, (name, spec) in enumerate(sorted(specs.items())):
        if i >= PROJECT_MAX:
            warns.append({"file": f"{name}.md", "source": "project", "error": f"más de {PROJECT_MAX} agentes de proyecto: se ignora"})
            continue
        why = needs_approval(spec)
        try:
            sha = _sha(_file(root, name)) if why else ""
        except OSError:
            continue
        if not why or known.get(name) == sha:
            ok[name] = spec
        else:
            pending.append({"name": name, "description": spec.description, "sha256": sha, "reasons": why, "changed": name in known})
    return ok, pending, warns
