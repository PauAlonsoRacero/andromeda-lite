"""index.py — ART2-020: índice REGENERABLE de artefactos (`<almacén>/_index.json`).

`list()` no abre ningún `artifact.json` mientras nada cambie: compara por cada carpeta (mtime_ns, tamaño, inodo) del fichero —un `stat`—
con lo que recuerda el índice y solo relee las entradas cambiadas o nuevas. El índice es una caché pura (se puede borrar: se rehace
entero) y se escribe solo si algo cambió, así que editar no paga por él. Las entradas llevan lo mínimo para listar y para las cuotas por
proyecto: id, tipo, título, revisión, fecha, project_id y bytes de assets."""
from __future__ import annotations

import contextlib
import json
import os
import re
from pathlib import Path

from app.artifacts.locking import artifact_lock
from app.data.version_store import atomic_write

INDEX_FILE = "_index.json"
_ID = re.compile(r"^[a-f0-9]{12}$")
FIELDS = ("id", "type", "title", "revision", "updated")
STATS = {"reads": 0, "rebuilds": 0, "writes": 0}          # contadores para las pruebas (cuántos artifact.json se abrieron)


def _entry_from(art: dict) -> dict:
    e = {k: art.get(k) for k in FIELDS}
    if art.get("project_id"):
        e["project_id"] = art["project_id"]
    e["ab"] = unique_bytes(art)
    return e


def unique_bytes(art: dict) -> int:
    """Bytes de assets contando una sola vez los que tienen el mismo hash (deduplicados)."""
    u = {a.get("sha256"): int(a.get("size") or 0) for a in art.get("assets", []) if isinstance(a, dict)}
    return sum(u.values())


def _sig(st: os.stat_result) -> list[int]:
    return [st.st_mtime_ns, st.st_size, st.st_ino]


def _read_index(base: Path) -> dict:
    try:
        d = json.loads((base / INDEX_FILE).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) and d.get("v") == 1 and isinstance(d.get("a"), dict) else {}
    except (OSError, ValueError):
        return {}


def entries(base: Path | str) -> dict[str, dict]:
    """Entradas vigentes {id: entrada}. Autorreparable: carpeta nueva → se lee; carpeta que desaparece → se quita."""
    base = Path(base)
    if not base.is_dir():
        return {}
    old = _read_index(base).get("a", {})
    new: dict[str, dict] = {}
    changed = False
    with os.scandir(base) as it:
        names = sorted(e.name for e in it if _ID.match(e.name) and e.is_dir(follow_symlinks=False))
    for name in names:
        f = base / name / "artifact.json"
        try:
            sig = _sig(f.stat())
        except OSError:
            continue
        prev = old.get(name)
        if prev and prev.get("sig") == sig:
            new[name] = prev
            continue
        try:
            STATS["reads"] += 1
            art = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        e = _entry_from(art)
        e["sig"] = sig
        new[name] = e
        changed = True
    if set(new) != set(old):
        changed = True
    if changed:
        STATS["writes"] += 1
        with contextlib.suppress(OSError):               # una carpeta de solo lectura no debe romper el listado
            with artifact_lock(base, "_index", timeout=5.0):
                atomic_write(base / INDEX_FILE, json.dumps({"v": 1, "a": new}, ensure_ascii=False).encode("utf-8"))
    return new


def rebuild(base: Path | str) -> dict[str, dict]:
    """Borra el índice y lo rehace leyendo cada artefacto (recuperación explícita)."""
    base = Path(base)
    STATS["rebuilds"] += 1
    with contextlib.suppress(OSError):
        (base / INDEX_FILE).unlink()
    return entries(base)


def project_bytes(base: Path | str, project_id: str) -> int:
    return sum(int(e.get("ab") or 0) for e in entries(base).values() if e.get("project_id") == project_id)
