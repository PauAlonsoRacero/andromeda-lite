"""core/install_trust.py — AD4 IN: listas de confianza del servidor para `install_tx` (`app.state.install_trust`).

`builtin_ids`: ids de lo que viaja DENTRO del producto y es propio (plugins de `config/plugins` con origen local/andromeda y las skills
cuya PROCEDENCIA.json dice `origen: andromeda`). `verified`: «builtin:skill:<id>» → huella de contenido de la skill tal como la calcula
`install_tx` para el diseño de archivos `skills/<id>/SKILL.md` (el sha256 se RECALCULA del disco y debe coincidir con PROCEDENCIA.json;
si no coincide, esa skill no se marca verificada). Nada de terceros: las `externa-adaptada` quedan fuera y siguen siendo «comunidad»/«local».
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from app.platform_support.fastyaml import safe_load

_OWN = ("local", "andromeda")


def content_sha(skill_id: str, skill_md: bytes) -> str:
    from app.installation.transactions import _h
    return _h(sorted([(f"skills/{skill_id}/SKILL.md", hashlib.sha256(skill_md).hexdigest())]))


def source_of(skill_id: str) -> str:
    return f"builtin:skill:{skill_id}"


def _json(p: Path) -> dict:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _plugin_origin(p: Path) -> str:
    try:
        d = safe_load(p.read_text(encoding="utf-8")) or {}
        return str(d.get("origin") or "")
    except Exception:                                              # noqa: BLE001
        return ""


def build(config_dir: str | Path) -> dict:
    cfg = Path(config_dir)
    builtin: set[str] = set()
    verified: dict[str, str] = {}

    def skills(proc: Path, base: Path) -> None:
        for sid, v in (_json(proc).get("skills") or {}).items():
            if not isinstance(v, dict) or v.get("origen") != "andromeda" or v.get("verificada") is not True:
                continue
            for md in (base / sid / "SKILL.md", base / "skills" / sid / "SKILL.md"):
                try:
                    raw = md.read_bytes()
                except OSError:
                    continue
                if hashlib.sha256(raw).hexdigest() == v.get("sha256"):
                    builtin.add(sid)
                    verified[source_of(sid)] = content_sha(sid, raw)
                break

    skills(cfg / "skills" / "PROCEDENCIA.json", cfg / "skills")
    for sub in ("llm", "adaptadas"):
        skills(cfg / "skills" / sub / "PROCEDENCIA.json", cfg / "skills" / sub)
    pdir = cfg / "plugins"
    for d in sorted(pdir.iterdir()) if pdir.is_dir() else []:
        py = d / "plugin.yaml"
        if d.is_dir() and py.is_file() and _plugin_origin(py) in _OWN:
            builtin.add(d.name)
            skills(d / "PROCEDENCIA.json", d / "skills")
    return {"builtin_ids": sorted(builtin), "verified": verified}
