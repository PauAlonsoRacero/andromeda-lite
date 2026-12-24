"""core/local_data.py — CC-25: inventario y purga de datos locales POR PROYECTO (carpeta de código), con vista previa, motivo y confirmación.

Qué guarda Andromeda en disco por cada carpeta/proyecto (todo bajo la carpeta de datos, nunca dentro del repositorio):
  · versions        — historial de cambios del agente (puntos de control; permite deshacer/volver). Una carpeta por proyecto.
  · context_archive — transcripciones originales de tramos resumidos (CC-04), por conversación.
  · summaries       — resúmenes de compactación y su registro (summaries.db), por conversación.
  · rewind_queue    — cola de «rehacer» tras volver a un punto, por conversación.
  · turn_log        — trabajo de una tarea cortada, para poder continuarla (data/turn_log.py), por conversación.
  · recipes         — aprobaciones de recetas run/verify de esa carpeta (recipe_approvals.json).
Reglas: (1) la purga SOLO toca esas rutas, calculadas a partir de la carpeta y las conversaciones indicadas; nada fuera de la carpeta de
datos ni de otro proyecto. (2) Dos pasos: `plan()` (solo lectura: qué, cuánto y por qué) y `purge(plan, confirm)` con la huella de
lo mostrado; si lo que se borraría cambió, se rechaza. (3) Los archivos se sobrescriben con ceros (mejor esfuerzo) antes de borrarlos y
las bases SQLite se compactan (VACUUM con secure_delete): no se queda texto legible en páginas libres. NO es borrado forense: en SSD,
copias de seguridad, instantáneas del sistema o la papelera del sistema pueden conservar datos (se avisa en `caveats`).
(4) `write_transcripts` (local_data.json): con false, Andromeda no escribe transcripciones nuevas (los archivos de CC-04 y turn_log).
Sin red, sin secretos; el informe son nombres relativos y cifras, nunca contenido.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
from pathlib import Path

from app.data import turn_log
from app.data.db import open_db, open_read_only

SETTINGS = "local_data.json"
_SAFE = re.compile(r"[^A-Za-z0-9_.-]")
CAVEATS = ("no_forensic_delete", "backups_and_snapshots_not_touched")
MAX_OVERWRITE = 64 * 1024 * 1024
KINDS = ("versions", "context_archive", "summaries", "rewind_queue", "turn_log", "recipes")


class LocalDataError(ValueError):
    pass


# ── ajuste «sin escritura de transcripciones» ───────────────────────────────
def settings(data_dir: Path) -> dict:
    try:
        d = json.loads((Path(data_dir) / SETTINGS).read_text(encoding="utf-8"))
        return {"write_transcripts": d.get("write_transcripts") is not False} if isinstance(d, dict) else {"write_transcripts": True}
    except (OSError, ValueError):
        return {"write_transcripts": True}


def set_write_transcripts(data_dir: Path, value: bool) -> dict:
    from app.platform_support.fsutil import atomic_write_json
    Path(data_dir).mkdir(parents=True, exist_ok=True)
    atomic_write_json(Path(data_dir) / SETTINGS, {"write_transcripts": bool(value)})
    return settings(data_dir)


# ── rutas por proyecto ──────────────────────────────────────────────────────
def _versions_dir(data_dir: Path, root: Path) -> Path:
    from app.data.version_store import path_key
    h = hashlib.sha1(path_key(str(Path(root).resolve())).encode("utf-8"), usedforsecurity=False).hexdigest()[:16]
    return Path(data_dir) / "versions" / h


def _conv_dir(data_dir: Path, conv: str) -> Path:
    return Path(data_dir) / "context_archive" / (_SAFE.sub("_", conv or "conv")[:96] or "conv")


def _size(p: Path) -> tuple[int, int]:
    if p.is_file():
        return p.stat().st_size, 1
    tot = n = 0
    for f in p.rglob("*"):
        try:
            if f.is_file() and not f.is_symlink():
                tot += f.stat().st_size
                n += 1
        except OSError:
            continue
    return tot, n


def _summ_rows(data_dir: Path, convs: list[str]) -> int:
    db = Path(data_dir) / "summaries.db"
    if not db.is_file() or not convs:
        return 0
    try:
        c = open_read_only(db)
        try:
            return sum(c.execute("SELECT COUNT(*) FROM summaries WHERE conv=?", (v,)).fetchone()[0]
                       + c.execute("SELECT COUNT(*) FROM summary_log WHERE conv=?", (v,)).fetchone()[0] for v in convs)
        finally:
            c.close()
    except sqlite3.Error:
        return 0


def _approval_key(root: Path) -> str:
    return os.path.normcase(str(Path(root).resolve()))


def inventory(data_dir: Path, root: Path, convs: list[str] | None = None) -> dict:
    """Qué hay en disco de ESTA carpeta (y de las conversaciones indicadas). Solo lectura."""
    dd, convs = Path(data_dir), [str(c)[:128] for c in (convs or [])][:200]
    items: list[dict] = []
    v = _versions_dir(dd, root)
    if v.is_dir():
        b, n = _size(v)
        items.append({"id": "versions", "kind": "versions", "path": v.relative_to(dd).as_posix(), "bytes": b, "files": n,
                      "reason": "historial de cambios del agente en esta carpeta (se pierde el «deshacer» y «volver a un punto»)"})
    for c in convs:
        d = _conv_dir(dd, c)
        if d.is_dir():
            b, n = _size(d)
            items.append({"id": f"context_archive:{c}", "kind": "context_archive", "path": d.relative_to(dd).as_posix(), "bytes": b, "files": n,
                          "reason": "transcripciones originales de tramos resumidos de esta conversación"})
        cortadas = turn_log.files_of(dd, c)
        if cortadas:
            items.append({"id": f"turn_log:{c}", "kind": "turn_log", "path": turn_log.DIR, "bytes": sum(_size(f)[0] for f in cortadas),
                          "files": len(cortadas), "reason": "trabajo guardado de una tarea cortada (ya no se podrá continuar donde estaba)"})
    filas = _summ_rows(dd, convs)
    if filas:
        items.append({"id": "summaries", "kind": "summaries", "path": "summaries.db", "bytes": None, "files": filas,
                      "reason": "resúmenes de compactación y su registro (texto derivado de la conversación)"})
    try:
        q = json.loads((dd / "rewind_queue.json").read_text(encoding="utf-8"))
        hits = [c for c in convs if isinstance(q, dict) and c in (q.get("queues", q) if isinstance(q.get("queues", q), dict) else {})]
    except (OSError, ValueError, AttributeError):
        hits = []
    if hits:
        items.append({"id": "rewind_queue", "kind": "rewind_queue", "path": "rewind_queue.json", "bytes": None, "files": len(hits),
                      "reason": "mensajes retirados al volver a un punto, guardados para rehacer"})
    try:
        ap = json.loads((dd / "recipe_approvals.json").read_text(encoding="utf-8"))
        if _approval_key(root) in ap:
            items.append({"id": "recipes", "kind": "recipes", "path": "recipe_approvals.json", "bytes": None, "files": len(ap[_approval_key(root)]),
                          "reason": "aprobaciones de recetas run/verify de esta carpeta (habrá que volver a aprobarlas)"})
    except (OSError, ValueError, TypeError):
        pass
    return {"items": items, "total_bytes": sum(i["bytes"] or 0 for i in items), "settings": settings(dd), "caveats": list(CAVEATS)}


def plan(data_dir: Path, root: Path, convs: list[str] | None = None, kinds: list[str] | None = None) -> dict:
    """Vista previa de la purga (no toca nada). `kinds` acota qué categorías; por defecto, todas las del inventario."""
    inv = inventory(data_dir, root, convs)
    if kinds is not None:
        malos = [k for k in kinds if k not in KINDS]
        if malos:
            raise LocalDataError(f"categoría desconocida: {malos[0]}")
        inv["items"] = [i for i in inv["items"] if i["kind"] in kinds]
    base = json.dumps([[i["id"], i["path"], i["bytes"], i["files"]] for i in inv["items"]] + [str(Path(root).resolve()), sorted(convs or [])], sort_keys=True)
    return {**inv, "root": str(Path(root).resolve()), "convs": list(convs or []), "total_bytes": sum(i["bytes"] or 0 for i in inv["items"]),
            "confirm": hashlib.sha256(base.encode("utf-8")).hexdigest()[:24]}


# ── borrado ─────────────────────────────────────────────────────────────────
def _wipe_file(f: Path) -> None:
    try:
        n = f.stat().st_size
        if f.is_file() and not f.is_symlink() and 0 < n <= MAX_OVERWRITE:
            with open(f, "r+b") as h:
                h.write(b"\0" * n)
                h.flush()
                os.fsync(h.fileno())
    except OSError:
        pass
    f.unlink(missing_ok=True)


def _wipe_tree(d: Path) -> None:
    for f in sorted(d.rglob("*"), key=lambda x: len(x.parts), reverse=True):
        if f.is_symlink() or f.is_file():
            _wipe_file(f)
    shutil.rmtree(d, ignore_errors=True)


def _inside(dd: Path, p: Path, allowed: tuple[str, ...]) -> bool:
    try:
        r = p.resolve()
    except OSError:
        return False
    return any(str(r).startswith(str((dd / a).resolve()) + os.sep) for a in allowed)


def purge(data_dir: Path, root: Path, convs: list[str] | None, confirm: str, kinds: list[str] | None = None) -> dict:
    """Borra lo mostrado por `plan` (misma huella). Idempotente. Devuelve cifras por categoría; nunca contenido."""
    dd = Path(data_dir)
    p = plan(dd, root, convs, kinds)
    if confirm != p["confirm"]:
        raise LocalDataError("lo que se borraría ya no es lo que se mostró: vuelve a pedir la vista previa")
    done: dict[str, int] = {}
    for it in p["items"]:
        k = it["kind"]
        if k == "versions":
            d = dd / it["path"]
            if not _inside(dd, d, ("versions",)):
                raise LocalDataError("ruta fuera de las permitidas")
            try:                                                         # que ningún almacén abierto en este proceso la reescriba
                from app.data import version_store as vs
                with vs._STORES_LOCK:
                    for key in [k2 for k2, s in vs._STORES.items() if Path(s.dir).resolve() == d.resolve()]:
                        vs._STORES.pop(key).close()
            except Exception:                                            # noqa: BLE001
                pass
            _wipe_tree(d)
        elif k == "context_archive":
            d = dd / it["path"]
            if not _inside(dd, d, ("context_archive",)):
                raise LocalDataError("ruta fuera de las permitidas")
            _wipe_tree(d)
        elif k == "summaries":
            _purge_summaries(dd, list(convs or []))
        elif k == "rewind_queue":
            from app.code.rewind_queue import RewindQueueStore
            st = RewindQueueStore(dd)
            for c in convs or []:
                st.delete(c)
        elif k == "turn_log":
            for f in turn_log.files_of(dd, it["id"].partition(":")[2]):
                _wipe_file(f)
        elif k == "recipes":
            f = dd / "recipe_approvals.json"
            ap = json.loads(f.read_text(encoding="utf-8"))
            ap.pop(_approval_key(root), None)
            from app.platform_support.fsutil import atomic_write_text
            atomic_write_text(f, json.dumps(ap, ensure_ascii=False, indent=1))
        done[k] = done.get(k, 0) + 1
    return {"purged": done, "after": inventory(dd, root, convs)["items"], "caveats": list(CAVEATS)}


def _purge_summaries(dd: Path, convs: list[str]) -> None:
    db = dd / "summaries.db"
    if not db.is_file():
        return
    c = open_db(db)
    try:
        c.execute("PRAGMA secure_delete=ON")
        for v in convs:
            c.execute("DELETE FROM summaries WHERE conv=?", (v,))
            c.execute("DELETE FROM summary_log WHERE conv=?", (v,))
        c.commit()
        c.execute("VACUUM")
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")                  # el texto borrado no se queda en el registro WAL
    finally:
        c.close()
