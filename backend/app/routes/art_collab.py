"""art_collab.py — rutas de colaboración persona↔agente sobre artefactos (ART2-006/008/009/010).

 POST /api/art/{id}/blocks                    parche por bloque (ids estables) con rebase por id entre estructuras distintas
 POST /api/art/{id}/blocks/ensure-ids         migra un documento antiguo (una revisión «system»)
 GET  /api/art/{id}/revision                  revisión actual (barato: lo consulta el lienzo mientras el agente trabaja)
 GET  /api/art/{id}/revisions/{rev}/diff      qué cambió una revisión (por bloque / celda / campo)
 POST /api/art/{id}/revisions/{rev}/undo      «Deshacer este cambio» (operación inversa; 409 si se tocó después)
 POST /api/art/{id}/undo · /redo              Deshacer / Rehacer un paso de cualquiera (persona, asistente, utilidad)
 *    /api/art/{id}/comments…                 hilos anclados y notas para el agente
 *    /api/art/{id}/selection, /targeted      edición dirigida por selección (región + confirmación)
Todo contenido es no fiable y se valida en el almacén; aquí solo se decide quién pisa a quién."""
from __future__ import annotations

import json
import uuid

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from app.artifacts import comments as _comments
from app.artifacts import diff_rev as _diff
from app.artifacts import selection as _sel
from app.artifacts.kinds import docs as _docs
from app.artifacts.store import ArtifactError, Conflict, NotFound
from app.artifacts.tools import store
from app.data.version_store import atomic_write

router = APIRouter(prefix="/api/art", tags=["Artefactos · colaboración"])
_ID_OPS = ("block_set", "block_insert", "block_delete", "block_move")


def _err(exc: Exception):
    return HTTPException(404 if isinstance(exc, NotFound) else 400, str(exc))


def _conflict_json(exc: Conflict) -> JSONResponse:
    return JSONResponse({"conflict": exc.conflict_id, "current": exc.current, "paths": ["/" + "/".join(p) for p in exc.paths]}, status_code=409)


def _op_ids(op: dict) -> tuple[str, str | None]:
    """(clase, id) de una operación por bloque: set | delete | move | insert(anchor)."""
    o = op.get("op")
    if o == "block_set":
        return "set", op.get("id")
    if o == "block_delete":
        return "delete", op.get("id")
    if o == "block_move":
        return "move", op.get("id")
    if o == "block_insert":
        return "insert", op.get("after") if op.get("after") not in (None, "", "start", "end") else None
    p = str(op.get("path") or "")
    seg = p[8:].split("/", 1)[0] if p.startswith("/blocks/") else ""
    return ("set", seg) if seg and not seg.isdigit() and seg != "-" else ("other", None)


def block_conflicts(s, aid: str, base_revision: int, ops: list[dict]) -> list[str]:
    """Ids de bloque sobre los que el parche choca con lo ocurrido desde `base_revision` (comparando por ID, no por posición).
    Dos ediciones en bloques distintos nunca chocan aunque se hayan insertado, borrado o movido otros entre medias."""
    art = s.get(aid)
    if base_revision == art["revision"]:
        return []
    old = s.revision_content(aid, base_revision)
    ob, nb = old.get("blocks", []), art["content"].get("blocks", [])
    if not (ob and all(b.get("id") for b in ob)):
        return ["*"]                                                                  # la base no tenía ids: no se puede razonar por bloque
    ch = _diff.block_changes(ob, nb) if all(b.get("id") for b in nb) else []
    if not all(b.get("id") for b in nb):
        return ["*"]
    modified = {c["id"] for c in ch if c["op"] == "set"}
    deleted = {c["id"] for c in ch if c["op"] == "remove"}
    moved = {c["id"] for c in ch if c["op"] == "move"}
    bad: list[str] = []
    for o in ops:
        kind, i = _op_ids(o)
        if kind == "set" and i in modified | deleted:
            bad.append(i)
        elif kind == "delete" and i in modified | deleted:
            bad.append(i)
        elif kind == "move" and i in deleted | moved:
            bad.append(i)
        elif kind == "insert" and i in deleted:
            bad.append(i)
    return sorted(set(bad))


def apply_block_ops(s, aid: str, base_revision, ops, *, actor: str = "user", coalesce: bool = False) -> dict:
    """Aplica operaciones por bloque. Devuelve el artefacto nuevo o lanza Conflict (guardado como conflicto del almacén)."""
    art = s.get(aid)
    if art["type"] != "docs":
        raise ArtifactError("las operaciones por bloque son de los documentos")
    if isinstance(base_revision, bool) or not isinstance(base_revision, int) or not 1 <= base_revision <= art["revision"]:
        raise ArtifactError(f"revisión base no válida (la actual es {art['revision']})")
    if not isinstance(ops, list) or not ops or not all(isinstance(o, dict) for o in ops):
        raise ArtifactError("«ops» debe ser una lista no vacía")
    if all(_op_ids(o)[0] != "other" or o.get("op") == "blocks_ensure_ids" for o in ops):
        bad = block_conflicts(s, aid, base_revision, [o for o in ops if o.get("op") != "blocks_ensure_ids"])
        if bad:
            cid = uuid.uuid4().hex[:8]
            atomic_write(s._d(aid) / "conflicts" / f"{cid}.json", json.dumps(                       # noqa: SLF001
                {"id": cid, "ts": _docs_now(), "actor": actor, "base_revision": base_revision, "ops": ops}, ensure_ascii=False).encode("utf-8"))
            raise Conflict(cid, art, [["blocks", b] for b in bad])
        # sin choque por id: se aplica sobre la revisión ACTUAL (los ids se resuelven a índices ahora)
        return s.patch(aid, art["revision"], ops, actor=actor, coalesce=coalesce and actor == "user")
    return s.patch(aid, base_revision, ops, actor=actor, coalesce=coalesce and actor == "user")   # operaciones por índice: el almacén decide


def _docs_now() -> str:
    import time
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


async def _json(request: Request) -> dict:
    try:
        b = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "el cuerpo debe ser JSON") from exc
    if not isinstance(b, dict):
        raise HTTPException(400, "el cuerpo debe ser un objeto JSON")
    return b


# ── bloques ───────────────────────────────────────────────────────────────────────────────────────────────────────
@router.post("/{aid}/blocks")
async def blocks(aid: str, request: Request) -> JSONResponse:
    b = await _json(request)
    try:
        return JSONResponse(apply_block_ops(store(), aid, b.get("base_revision"), b.get("ops"), actor=str(b.get("actor") or "user")[:20], coalesce=bool(b.get("coalesce"))))
    except Conflict as exc:
        return _conflict_json(exc)
    except (ArtifactError, ValueError) as exc:
        raise _err(exc) from exc


@router.post("/{aid}/blocks/ensure-ids")
async def ensure_ids(aid: str) -> JSONResponse:
    s = store()
    try:
        art = s.get(aid)
        if art["type"] != "docs":
            raise ArtifactError("solo los documentos tienen bloques")
        if all(x.get("id") for x in art["content"]["blocks"]):
            return JSONResponse(art)
        return JSONResponse(s.patch(aid, art["revision"], [{"op": "blocks_ensure_ids"}], actor="system"))
    except Conflict as exc:
        return _conflict_json(exc)
    except (ArtifactError, ValueError) as exc:
        raise _err(exc) from exc


@router.get("/{aid}/revision")
async def revision(aid: str) -> JSONResponse:
    s = store()
    try:
        a = s.get(aid)
        return JSONResponse({"id": aid, "revision": a["revision"], "updated": a["updated"], "actor": s.producer(aid, a["revision"])})
    except ArtifactError as exc:
        raise _err(exc) from exc


# ── diff y deshacer ───────────────────────────────────────────────────────────────────────────────────────────────
@router.get("/{aid}/revisions/{rev}/diff")
async def rev_diff(aid: str, rev: int) -> JSONResponse:
    try:
        return JSONResponse(_diff.revision_diff(store(), aid, rev))
    except ArtifactError as exc:
        raise _err(exc) from exc


@router.post("/{aid}/revisions/{rev}/undo")
async def rev_undo(aid: str, rev: int, request: Request) -> JSONResponse:
    b = await _json(request) if (await request.body()) else {}
    try:
        r = _diff.undo_revision(store(), aid, rev, actor="user", partial=bool(b.get("partial")))
        return JSONResponse({**r["art"], "undone": r["undone"], "skipped": r["skipped"]})
    except _diff.UndoConflict as exc:
        return JSONResponse({"conflict": "undo", "conflicts": exc.conflicts}, status_code=409)
    except (ArtifactError, ValueError) as exc:
        raise _err(exc) from exc


async def _step(aid: str, direction: str, request: Request) -> JSONResponse:
    b = await _json(request) if (await request.body()) else {}
    base = b.get("base_revision")
    if base is not None and (isinstance(base, bool) or not isinstance(base, int)):
        raise HTTPException(400, "«base_revision» debe ser un entero")
    try:
        return JSONResponse(store().step(aid, direction, base))
    except Conflict as exc:
        return _conflict_json(exc)
    except (ArtifactError, ValueError) as exc:
        raise _err(exc) from exc


@router.post("/{aid}/undo")
async def undo(aid: str, request: Request) -> JSONResponse:
    """Deshacer el último paso como revisión nueva. 400 si no queda nada; 409 con el artefacto actual si `base_revision` es vieja."""
    return await _step(aid, "undo", request)


@router.post("/{aid}/redo")
async def redo(aid: str, request: Request) -> JSONResponse:
    """Rehacer el último paso deshecho. Editar después de deshacer vacía la lista de Rehacer."""
    return await _step(aid, "redo", request)


# ── comentarios ───────────────────────────────────────────────────────────────────────────────────────────────────
@router.get("/{aid}/comments")
async def comments_list(aid: str, status: str | None = None) -> JSONResponse:
    try:
        return JSONResponse({"threads": _comments.list_threads(store(), aid, status)})
    except ArtifactError as exc:
        raise _err(exc) from exc


@router.get("/{aid}/comments/agent")
async def comments_agent(aid: str) -> JSONResponse:
    """Lo que vería el agente: solo hilos abiertos y activados."""
    try:
        s = store()
        return JSONResponse({"notes": _comments.agent_notes(s, aid), "text": _comments.agent_notes_text(s, aid)})
    except ArtifactError as exc:
        raise _err(exc) from exc


@router.post("/{aid}/comments")
async def comments_create(aid: str, request: Request) -> JSONResponse:
    b = await _json(request)
    try:
        return JSONResponse(_comments.create_thread(store(), aid, b.get("anchor"), b.get("text")))
    except ArtifactError as exc:
        raise _err(exc) from exc


@router.post("/{aid}/comments/{tid}/{action}")
async def comments_action(aid: str, tid: str, action: str, request: Request) -> JSONResponse:
    b = await _json(request) if (await request.body()) else {}
    s = store()
    try:
        if action == "reply":
            return JSONResponse(_comments.reply(s, aid, tid, b.get("text"), author="user"))
        if action == "status":
            return JSONResponse(_comments.set_status(s, aid, tid, str(b.get("status") or "")))
        if action == "agent":
            return JSONResponse(_comments.set_agent(s, aid, tid, bool(b.get("on"))))
        if action == "delete":
            return JSONResponse(_comments.delete_thread(s, aid, tid))
    except ArtifactError as exc:
        raise _err(exc) from exc
    raise HTTPException(404, "acción desconocida")


# ── selección y edición dirigida ───────────────────────────────────────────────────────────────────────────────────
@router.post("/{aid}/selection")
async def selection_set(aid: str, request: Request) -> JSONResponse:
    b = await _json(request)
    try:
        if b.get("clear"):
            _sel.clear_active(store(), aid)
            return JSONResponse({"cleared": True})
        return JSONResponse(_sel.set_active(store(), aid, b.get("ref"), str(b.get("snippet") or "")))
    except (ArtifactError, ValueError) as exc:
        raise _err(exc) from exc


@router.get("/{aid}/selection")
async def selection_get(aid: str) -> JSONResponse:
    try:
        store().get(aid)
    except ArtifactError as exc:
        raise _err(exc) from exc
    return JSONResponse({"selection": _sel.get_active(store(), aid)})


@router.post("/{aid}/targeted")
async def targeted(aid: str, request: Request) -> JSONResponse:
    """Parche acotado a una selección. 409 si la región cambió desde que se seleccionó; 422 si toca fuera y no hay `confirm`."""
    b = await _json(request)
    s = store()
    try:
        art = s.get(aid)
        ref = _sel.parse_ref(art, {**(b.get("ref") or {}), "base_revision": (b.get("ref") or {}).get("base_revision", b.get("base_revision", art["revision"]))})
        if _sel.region_changed(s, aid, ref):
            return JSONResponse({"conflict": "region", "reason": "la región seleccionada cambió desde que la elegiste", "ref": ref}, status_code=409)
        ops = b.get("ops")
        if not isinstance(ops, list) or not ops:
            raise ArtifactError("«ops» debe ser una lista no vacía")
        outside = _sel.outside_region(art, ref, ops)
        if outside and not b.get("confirm"):
            return JSONResponse({"needs_confirmation": True, "outside": outside}, status_code=422)
        base = ref["base_revision"]
        if art["type"] == "docs" and all(_op_ids(o)[0] != "other" for o in ops):
            return JSONResponse(apply_block_ops(s, aid, base, ops, actor=str(b.get("actor") or "user")[:20]))
        return JSONResponse(s.patch(aid, base, ops, actor=str(b.get("actor") or "user")[:20]))
    except Conflict as exc:
        return _conflict_json(exc)
    except (ArtifactError, ValueError) as exc:
        raise _err(exc) from exc


_ = _docs
