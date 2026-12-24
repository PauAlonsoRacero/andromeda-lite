"""core/project_store.py — proyectos canónicos en el backend (P62 + §11: el proyecto es el ámbito de fuentes, memoria,
conversaciones, ejecuciones, entregables y automatizaciones).

Antes los metadatos vivían solo en `localStorage['andromeda_projects']` del navegador; los archivos ya estaban en
`<datos>/projects/<id>/files`. Ahora cada proyecto tiene `<datos>/projects/<id>/project.json` con
{id, name, description, instructions, mode, schedule, conversationIds, preferences, revision, created, updated}.

  · import_from_browser(lista): explícita e IDEMPOTENTE (dos importaciones no duplican), conserva ids y relaciones,
    valida rutas/cuotas/Unicode, hace copia de seguridad antes y COMPRUEBA después; un proyecto que ya existe con otro
    contenido se informa como CONFLICTO y no se sobrescribe (nada de «gana el último» en silencio).
  · update(id, cambios, revision): control optimista; con otra revisión → ConflictError con la versión actual.
  · Escrituras atómicas (archivo temporal + replace): un fallo intermedio no deja un project.json a medias.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import unicodedata
from pathlib import Path

from app.memory.projects import _ID_OK, ProjectError, _data_dir
from app.platform_support.fsutil import atomic_write_json

CAMPOS = {"name": 200, "description": 2000, "instructions": 20_000, "mode": 16}
MAX_PROJECTS = 500
MAX_CONVS = 5000
_lock = threading.RLock()
logger = logging.getLogger("andromeda.project_store")


class ConflictError(Exception):
    def __init__(self, current: dict):
        super().__init__("conflicto de revisión")
        self.current = current


def _root() -> Path:
    return _data_dir() / "projects"


def _path(pid: str) -> Path:
    if not pid or not _ID_OK.match(pid):
        raise ProjectError("id de proyecto no válido")
    return _root() / pid / "project.json"


def _atomic_write(path: Path, data: dict) -> None:
    atomic_write_json(path, data, ensure_ascii=False, indent=1)


def normalize(p: dict) -> dict:
    """Valida y normaliza un proyecto (del navegador o de la API). Lanza ProjectError si no es válido."""
    if not isinstance(p, dict):
        raise ProjectError("proyecto no válido")
    pid = str(p.get("id") or "")
    _path(pid)
    out = {"id": pid}
    for k, tope in CAMPOS.items():
        v = p.get(k)
        v = "" if v is None else unicodedata.normalize("NFC", str(v))
        if len(v) > tope:
            raise ProjectError(f"«{k}» supera {tope} caracteres")
        out[k] = v
    if not out["name"].strip():
        raise ProjectError("el proyecto necesita un nombre")
    convs = p.get("conversationIds") or []
    if not isinstance(convs, list) or len(convs) > MAX_CONVS or not all(isinstance(c, str) and len(c) <= 80 for c in convs):
        raise ProjectError("conversationIds no válido")
    out["conversationIds"] = list(dict.fromkeys(convs))
    for k in ("schedule", "preferences"):
        v = p.get(k) or {}
        if not isinstance(v, dict) or len(json.dumps(v)) > 4000:
            raise ProjectError(f"«{k}» no válido")
        out[k] = v
    out["created"] = str(p.get("created") or p.get("createdAt") or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    out["revision"] = max(1, int(p.get("revision") or 1))
    out["updated"] = str(p.get("updated") or out["created"])
    return out


def _contenido(p: dict) -> dict:
    return {k: v for k, v in p.items() if k not in ("revision", "updated")}


def get(pid: str) -> dict | None:
    try:
        return json.loads(_path(pid).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def instructions_info(pid: str) -> dict | None:
    """PMN-008: versión canónica de las instrucciones de un proyecto: {revision, sha, chars, updated}. None si no existe.
    Es lo que se compara con lo que el navegador envió para detectar instrucciones viejas."""
    import hashlib
    p = get(pid)
    if p is None:
        return None
    ins = p.get("instructions") or ""
    return {"revision": int(p.get("revision") or 1), "sha": hashlib.sha256(ins.encode("utf-8")).hexdigest()[:16],
            "chars": len(ins), "updated": p.get("updated", "")}


def list_all() -> list[dict]:
    out = []
    root = _root()
    if not root.is_dir():
        return out
    for d in sorted(root.iterdir()):
        if d.is_dir() and _ID_OK.match(d.name):
            p = get(d.name)
            if p:
                out.append(p)
    return sorted(out, key=lambda p: p.get("updated", ""), reverse=True)


def create(p: dict) -> dict:
    with _lock:
        n = normalize(p)
        if get(n["id"]) is not None:
            raise ConflictError(get(n["id"]))
        if len(list_all()) >= MAX_PROJECTS:
            raise ProjectError(f"máximo {MAX_PROJECTS} proyectos")
        n["revision"] = 1
        _atomic_write(_path(n["id"]), n)
        return n


def update(pid: str, changes: dict, revision: int) -> dict:
    with _lock:
        cur = get(pid)
        if cur is None:
            raise ProjectError("no existe")
        if int(revision) != int(cur["revision"]):
            raise ConflictError(cur)
        n = normalize({**cur, **{k: v for k, v in changes.items() if k not in ("id", "revision", "created")}})
        n["revision"] = cur["revision"] + 1
        n["updated"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        _atomic_write(_path(pid), n)
        return n


def delete(pid: str, memory_store=None) -> bool:
    """Borra los METADATOS del proyecto (los archivos no se tocan aquí) y, AND-58, lo que el proyecto tiene como frontera de
    contexto: memoria de proyecto, hechos/bloques de ámbito `project:<id>`, páginas de wiki y vectores. Un id con formato no
    válido se rechaza (ProjectError) y un proyecto inexistente no purga nada (un id inventado no puede vaciar memoria)."""
    with _lock:
        try:
            _path(pid).unlink()
            borrado = True
        except FileNotFoundError:
            borrado = False
    from app.memory.projects import purge_vectors       # los vectores en caché son derivados del proyecto: se purgan con él
    purge_vectors(pid)
    if borrado:
        _purge_context(pid, memory_store)
    return borrado


def _purge_context(pid: str, memory_store=None) -> None:
    from app.memory import project_memory as pm
    from app.memory import wiki
    scope = f"project:{pid}"
    pm.purge(pid)
    try:
        wiki.purge_scope(_data_dir(), scope)
    except (OSError, ValueError):
        logger.warning("no se pudieron purgar las páginas de wiki del proyecto")
    if memory_store is not None:
        try:
            memory_store.purge_scope_sync(scope)
        except Exception:                                  # noqa: BLE001 — el borrado del proyecto no debe fallar por la memoria
            logger.warning("no se pudo purgar la memoria del proyecto", exc_info=True)


def import_from_browser(items: list, *, fail_after: int | None = None) -> dict:
    """Importa la lista de localStorage. `fail_after` solo para pruebas (simula un fallo a mitad)."""
    if not isinstance(items, list):
        raise ProjectError("se esperaba una lista de proyectos")
    with _lock:
        root = _root()
        root.mkdir(parents=True, exist_ok=True)
        bak = root / "_backups"
        bak.mkdir(exist_ok=True)
        copia = bak / f"antes-de-importar-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}.json"
        atomic_write_json(copia, {"backend": list_all(), "navegador": items}, ensure_ascii=False)
        res = {"imported": [], "unchanged": [], "conflicts": [], "invalid": [], "backup": copia.name}
        for i, raw in enumerate(items):
            if fail_after is not None and i >= fail_after:
                raise OSError("fallo simulado a mitad de la importación")
            try:
                n = normalize(raw)
            except ProjectError as exc:
                res["invalid"].append({"id": str((raw or {}).get("id") if isinstance(raw, dict) else "")[:80], "error": str(exc)})
                continue
            cur = get(n["id"])
            if cur is None:
                _atomic_write(_path(n["id"]), {**n, "revision": 1})
                res["imported"].append(n["id"])
            elif _contenido(cur) == _contenido({**n, "created": cur.get("created")}) or _contenido(cur) == _contenido(n):
                res["unchanged"].append(n["id"])
            else:
                res["conflicts"].append({"id": n["id"], "backend": cur, "navegador": n})
        # comprobación posterior: lo importado debe leerse igual que se escribió
        res["verified"] = all(get(pid) is not None and get(pid)["name"] == next(normalize(x)["name"] for x in items
                                                                                  if isinstance(x, dict) and x.get("id") == pid)
                              for pid in res["imported"])
        return res
