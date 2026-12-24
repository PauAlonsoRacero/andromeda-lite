"""memory/scope_policy.py — PMN-005: fronteras de memoria entre cuenta (global), proyecto y chat, decididas en el SERVIDOR.

Modelo (compatible con lo que ya hacía el producto):
  · Un proyecto NUNCA ve la memoria de otro proyecto (ámbito `project:<id>`; ya aplicado en `blocks`/`store`).
  · El chat sin proyecto solo ve lo global; no ve lo de ningún proyecto.
  · Un chat de proyecto ve lo suyo Y lo global por defecto (comportamiento histórico). NUEVO: la persona puede apagar «leer memoria
    global en este proyecto» (revocable); entonces el ámbito efectivo es `only:project:<id>`.
  · Lo del proyecto solo llega a lo global por PROMOCIÓN explícita: vista previa → confirmación → copia global con procedencia
    (`source_ref` = promoted:<ámbito>:<id>). El original no se mueve ni se borra. Nunca hay copia silenciosa.

El ámbito sale de `project_id` del servidor + este archivo (`<datos>/memory_scope_policy.json`), nunca de texto libre del prompt ni de
una nota recordada. Memoria no es permiso: nada de esto concede herramientas, red ni archivos.
"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path

FILE = "memory_scope_policy.json"
_ID = re.compile(r"^[A-Za-z0-9-]{6,64}$")
_lock = threading.RLock()


def _valid(pid) -> bool:
    return isinstance(pid, str) and bool(_ID.match(pid))


def _load(data_dir) -> dict:
    try:
        d = json.loads((Path(data_dir) / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def get(data_dir, pid: str) -> dict:
    """Política efectiva del proyecto. Valores no booleanos en disco se ignoran (por defecto: leer lo global, como siempre)."""
    ent = _load(data_dir).get(pid) if _valid(pid) else None
    v = ent.get("read_global") if isinstance(ent, dict) else None
    return {"read_global": v if isinstance(v, bool) else True}


def set_read_global(data_dir, pid: str, value) -> dict:
    if not _valid(pid) or not isinstance(value, bool):
        raise ValueError("proyecto o valor no válido")
    from app.platform_support.fsutil import atomic_write_text
    with _lock:
        d = _load(data_dir)
        d = {k: v for k, v in d.items() if _valid(k) and isinstance(v, dict)}
        d[pid] = {"read_global": value}
        Path(data_dir).mkdir(parents=True, exist_ok=True)
        atomic_write_text(Path(data_dir) / FILE, json.dumps(d, ensure_ascii=False, indent=1))
    return {"read_global": value}


def scope_for(data_dir, pid) -> str | None:
    """Ámbito de lectura del chat: None (solo global), `project:<id>` (lo suyo + global) o `only:project:<id>` (solo lo suyo)."""
    if not _valid(pid):
        return None
    return f"project:{pid}" if get(data_dir, pid)["read_global"] else f"only:project:{pid}"


def scope_for_project(pid) -> str | None:
    """Igual que `scope_for` con la carpeta de datos de la aplicación (los llamantes del chat/agente no la tienen a mano)."""
    from app.platform_support import paths
    try:
        return scope_for(paths.data_dir(), pid)
    except Exception:                                   # noqa: BLE001 — sin política legible: comportamiento histórico, no abrir de más
        return f"project:{pid}" if _valid(pid) else None


def _live_block(store, block_id: str):
    from app.memory import blocks as mb
    b = next((x for x in mb.list_blocks(store) if x.id == block_id), None)
    if b is None:
        raise KeyError(block_id)
    if not b.scope.startswith("project:"):
        raise ValueError("solo se promueve memoria de un proyecto")
    return b


def _existing_copy(store, b) -> str | None:
    ref = f"promoted:{b.scope}:{b.id}"
    with store._lock:
        r = store._db().execute("SELECT id FROM memories WHERE source_ref=? AND (valid_until IS NULL OR valid_until='') "
                                "AND scope='global'", (ref,)).fetchone()
    return r["id"] if r else None


def promote_preview(store, block_id: str) -> dict:
    """Qué se copiaría a lo global y de dónde viene. No escribe nada."""
    b = _live_block(store, block_id)
    return {"id": b.id, "text": b.value, "from_scope": b.scope, "to_scope": "global", "origin": b.origin, "belief": b.belief,
            "kind": b.kind, "created": b.created, "already_promoted": _existing_copy(store, b),
            "note": "La copia será visible desde cualquier chat y proyecto. El original sigue en su proyecto."}


def promote(store, block_id: str, *, confirm: bool = False) -> str:
    """Copia a global con procedencia. Sin `confirm=True` no hace nada (PermissionError). Idempotente: devuelve la copia existente."""
    import asyncio
    b = _live_block(store, block_id)
    if confirm is not True:
        raise PermissionError("promover memoria de un proyecto a global requiere confirmación explícita")
    with _lock:
        previa = _existing_copy(store, b)
        if previa:
            return previa
        return asyncio.run(store.add_fact(b.value, source="promotion", category="general", origin=b.origin, belief=b.belief,
                                          source_ref=f"promoted:{b.scope}:{b.id}", decide=False, by="user", scope="global"))
