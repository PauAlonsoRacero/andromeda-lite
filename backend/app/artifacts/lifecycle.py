"""lifecycle.py — ART2-020/027: historial por deltas con instantáneas, papelera con restaurar/purgar y retención.

Historial (formato en disco, retrocompatible: las filas viejas son todas instantáneas y se leen igual):
  · fila instantánea: {revision, ts, t, actor, title, paths, note, content}              (la de siempre)
  · fila delta:       {revision, ts, t, actor, title, paths, note, delta: [...]}         (sin `content`)
  · `group` (opcional): revisión cabeza del grupo de ediciones agrupadas (solo si el llamador pidió `coalesce`).
El delta es la DIFERENCIA ENTRE DOS ÁRBOLES JSON (no las operaciones del parche): se comprueba al crearlo que aplicarlo a la revisión
anterior da exactamente la nueva, y si no (o si pesa casi como el contenido) se escribe instantánea. Leer una revisión = la instantánea
más cercana hacia atrás + los deltas siguientes (cadena acotada por SNAP_EVERY). El historial no se reescribe (G-08)."""
from __future__ import annotations

import copy
import json
import re
import shutil
import time
from pathlib import Path

SNAP_EVERY = 50                 # como mucho 50 deltas seguidos entre instantáneas
SNAP_RATIO = 0.5                # un delta que pese más de la mitad del contenido se guarda como instantánea
COALESCE_WINDOW = 10.0          # s entre ediciones consecutivas del mismo actor para agruparlas
COALESCE_MAX_SECONDS = 300.0    # un grupo no dura más de 5 min
COALESCE_MAX_EDITS = 200
RETENTION_DAYS = 30
TRASH = "_papelera"
_TRASH_RE = re.compile(r"^([a-f0-9]{12})-(\d+)$")


# ── deltas entre árboles JSON ──
def diff(a, b, path: tuple = ()) -> list[dict]:
    """Entradas {"p": [camino], "v": valor} (fijar) o {"p": [camino], "d": 1} (borrar clave de objeto)."""
    if a == b and type(a) is type(b):
        return []
    if isinstance(a, dict) and isinstance(b, dict):
        out: list[dict] = []
        for k in a:
            if k not in b:
                out.append({"p": [*path, k], "d": 1})
        for k, v in b.items():
            if k not in a:
                out.append({"p": [*path, k], "v": v})
            else:
                out += diff(a[k], v, (*path, k))
        return out
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        out = []
        for i, (x, y) in enumerate(zip(a, b, strict=True)):
            out += diff(x, y, (*path, i))
        return out
    return [{"p": list(path), "v": b}]


def apply_delta(base, delta: list[dict]):
    doc = copy.deepcopy(base)
    for e in delta:
        p = e["p"]
        if not p:
            doc = copy.deepcopy(e["v"])
            continue
        cur = doc
        for k in p[:-1]:
            cur = cur[k]
        if e.get("d"):
            del cur[p[-1]]
        else:
            cur[p[-1]] = copy.deepcopy(e["v"])
    return doc


def _canon(x) -> str:
    return json.dumps(x, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def make_delta(prev, new) -> list[dict] | None:
    """Delta verificado (aplicarlo a `prev` da `new`) o None si no se puede expresar con garantías."""
    try:
        d = diff(prev, new)
        return d if _canon(apply_delta(prev, d)) == _canon(new) else None
    except (KeyError, IndexError, TypeError):
        return None


def wants_snapshot(revision: int, last_snap: int, delta: list[dict] | None, content_size: int) -> bool:
    if delta is None or revision <= 1 or revision - last_snap >= SNAP_EVERY:
        return True
    return len(json.dumps(delta, ensure_ascii=False)) > SNAP_RATIO * max(content_size, 1)


def coalesce_into(hist: dict | None, actor: str, now: float, revision: int) -> int | None:
    """Revisión cabeza del grupo si esta edición debe agruparse con la anterior (misma persona/agente, ventana corta); None si no."""
    if not hist or not hist.get("c") or hist.get("actor") != actor:
        return None
    if now - float(hist.get("t", 0)) > COALESCE_WINDOW or now - float(hist.get("gt", hist.get("t", 0))) > COALESCE_MAX_SECONDS:
        return None
    if int(hist.get("ge", 1)) >= COALESCE_MAX_EDITS:
        return None
    return int(hist.get("group") or revision - 1)


# ── papelera ──
def trash_dir(base: Path) -> Path:
    return Path(base) / TRASH


def trash_entries(base: Path) -> list[tuple[str, int, Path]]:
    """(id, instante de borrado, carpeta) de lo que hay en la papelera, lo más reciente primero. Solo lista nombres."""
    d = trash_dir(base)
    out = []
    if d.is_dir():
        for p in d.iterdir():
            m = _TRASH_RE.match(p.name)
            if m and p.is_dir():
                out.append((m.group(1), int(m.group(2)), p))
    return sorted(out, key=lambda e: e[1], reverse=True)


def dir_size(p: Path) -> int:
    n = 0
    for f in Path(p).rglob("*"):
        try:
            if f.is_file():
                n += f.stat().st_size
        except OSError:
            pass
    return n


def purge_dir(p: Path) -> int:
    """Borra por completo una carpeta de artefacto (historial, conflictos, assets y derivados como data_cache.json). Devuelve bytes liberados."""
    n = dir_size(p)
    shutil.rmtree(p, ignore_errors=True)
    return n


def expired(base: Path, max_age_days: float = RETENTION_DAYS, now: float | None = None) -> list[tuple[str, int, Path]]:
    cut = (now if now is not None else time.time()) - max_age_days * 86400
    return [e for e in trash_entries(base) if e[1] < cut]
