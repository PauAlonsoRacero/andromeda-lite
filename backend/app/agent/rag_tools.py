"""agent/rag_tools.py — search_docs / read_doc_chunk sobre los documentos del proyecto (P19, niveles high/ultra)."""
from __future__ import annotations

import json
import secrets
import time
from threading import Lock

from app.execution.tools import Tool, ToolContext, ToolError, ToolRegistry, _obj, _str

_CACHE: dict[str, tuple[float, object, tuple]] = {}
TTL_S = 60
_CACHE_LIMIT = 12
_CACHE_LOCK = Lock()


def _remember(key, index, sig):
    with _CACHE_LOCK:
        _CACHE[key] = (time.monotonic(), index, sig)
        while len(_CACHE) > _CACHE_LIMIT:
            del _CACHE[min(_CACHE, key=lambda k: _CACHE[k][0])]


def _signature(pid: str) -> tuple:
    """Huella de los archivos del proyecto (ruta, tamaño, mtime): si cambia —p. ej. un archivo borrado o revocado— la instantánea
    en caché deja de valer YA, no al cabo del TTL (V2-RAG-01: revocación antes de mostrar)."""
    from app.memory.projects import list_files, project_root
    root = project_root(pid)
    sig = []
    for a in list_files(pid):
        try:
            st = (root / a["path"]).stat()
        except OSError:
            continue
        sig.append((a["path"], st.st_size, st.st_mtime_ns))
    return tuple(sig)


def _index(ctx: ToolContext):
    pid = ctx.extra.get("project_id")
    if not pid:
        raise ToolError("search_docs solo funciona en conversaciones de un proyecto con documentos")
    sig = _signature(pid)
    hit = _CACHE.get(pid)
    if hit and time.monotonic() - hit[0] < TTL_S and hit[2] == sig:
        return hit[1]
    from app.memory.projects import project_chunks
    from app.memory.rag_tool import DocIndex
    idx = DocIndex(project_chunks(pid, ""))
    _remember(pid, idx, sig)
    return idx


def _nonce(ctx: ToolContext) -> str:
    return ctx.extra.setdefault("rag_nonce", secrets.token_hex(4))


def _t_search(ctx: ToolContext, a: dict) -> str:
    from app.memory.rag_tool import spotlight
    from app.memory.recall import RecallResult, query_ref
    q = str(a.get("query") or "")
    alcance = f"project:{ctx.extra.get('project_id') or ''}"
    try:
        idx = _index(ctx)
    except ToolError:
        raise
    except Exception:                                      # noqa: BLE001 — índice caído: NO es «no hay documentos»
        rr = RecallResult("unavailable", [], "no_index", alcance, query_ref(q), False, True)
        return f"[documentos: {rr.status}] {rr.explain()}"
    try:
        k, mt = int(a.get("k") or 3), int(a.get("max_tokens") or 600)
    except (TypeError, ValueError):
        k, mt = 3, 600
    if not getattr(idx, "chunks", None):                   # NEW-22: consulta completa sobre un alcance sin documentos
        return "[] — no hay documentos en este proyecto (búsqueda completa): dilo así al usuario."
    try:
        hits = idx.search(q, k=k, max_tokens=min(mt, 2000))
    except Exception:                                      # noqa: BLE001
        rr = RecallResult("unavailable", [], "query_failed", alcance, query_ref(q), False, True)
        return f"[documentos: {rr.status}] {rr.explain()}"
    if not hits:
        return "[] — sin coincidencias en los documentos del proyecto (búsqueda completa): no hay base documental para esto; dilo así al usuario."
    ctx.extra.setdefault("rag_ids_seen", []).extend(h.id for h in hits)
    return spotlight(json.dumps([h.as_cited_dict() for h in hits], ensure_ascii=False), nonce=_nonce(ctx),
                     session=ctx.extra.get("permission_session"))


def _t_read(ctx: ToolContext, a: dict) -> str:
    from app.memory.rag_tool import spotlight
    idx = _index(ctx)
    cid = str(a.get("id") or "")
    txt = idx.read(cid, int(a.get("max_tokens") or 800))
    if txt is None:
        raise ToolError(f"no existe el fragmento {cid}; usa un id devuelto por search_docs")
    ctx.extra.setdefault("rag_ids_seen", []).append(cid)
    return spotlight(txt, nonce=_nonce(ctx), session=ctx.extra.get("permission_session"))


def _parent_index(ctx: ToolContext):
    """AND-205: índice padre-hijo del proyecto (mismo criterio de caducidad que `_index`)."""
    pid = ctx.extra.get("project_id")
    if not pid:
        raise ToolError("search_parents solo funciona en conversaciones de un proyecto con documentos")
    sig = _signature(pid)
    hit = _CACHE.get("parent:" + pid)
    if hit and time.monotonic() - hit[0] < TTL_S and hit[2] == sig:
        return hit[1]
    from app.memory.projects import _es_texto, _leer, list_files
    from app.memory.rag_parent import ParentChildIndex
    corpus = {a["path"]: _leer(pid, a["path"])[:200_000] for a in list_files(pid) if _es_texto(a["path"]) and a["size"] <= 400_000}
    idx = ParentChildIndex(corpus)
    _remember("parent:" + pid, idx, sig)
    return idx


def _guard(ctx: ToolContext):
    from app.memory.rag_parent import TwoStepGuard
    return ctx.extra.setdefault("rag_parent_guard", TwoStepGuard())


def _t_search_parents(ctx: ToolContext, a: dict) -> str:
    from app.memory.rag_parent import NO_RESULTS
    from app.memory.rag_tool import spotlight
    q, g = str(a.get("query") or ""), _guard(ctx)
    why = g.check("search", q)
    if why:
        return f"[error] {why}"
    hits = _parent_index(ctx).search(q, int(a.get("k") or 3))
    g.commit("search", q)
    if not hits:
        return NO_RESULTS + " — no hay base documental para esto; dilo así al usuario."
    return spotlight(json.dumps(hits, ensure_ascii=False), nonce=_nonce(ctx), session=ctx.extra.get("permission_session"))


def _t_read_parent(ctx: ToolContext, a: dict) -> str:
    from app.memory.rag_tool import spotlight
    pid, g = str(a.get("id") or ""), _guard(ctx)
    why = g.check("read", pid)
    if why:
        return f"[error] {why}"
    g.commit("read", pid)
    txt = _parent_index(ctx).read_parent(pid)
    return txt if txt.startswith("[sin padre]") else spotlight(txt, nonce=_nonce(ctx), session=ctx.extra.get("permission_session"))


def register_rag_tools(reg: ToolRegistry) -> None:
    import os
    if os.environ.get("ANDROMEDA_RAG_PARENT") == "1":      # AND-205: opt-in (sin medir con modelos reales)
        reg.register(Tool("search_parents", "Paso 1: busca en los documentos del proyecto y devuelve [{parent_id, path, extracto}] "
                          "o [sin resultados]. Empieza SIEMPRE por aquí; máx. 8 llamadas; no repitas consultas.",
                          _obj({"query": _str("Qué buscar"), "k": {"type": "integer", "description": "1-10 (por defecto 3)"}}, ["query"]),
                          _t_search_parents, read_only=True, category="documents"))
        reg.register(Tool("read_parent", "Paso 2: lee el padre completo de un resultado de search_parents (una vez por padre).",
                          _obj({"id": _str("parent_id devuelto por search_parents")}, ["id"]),
                          _t_read_parent, read_only=True, category="documents"))
    reg.register(Tool("search_docs",
                      "Busca en los documentos del proyecto (BM25 + significado). Devuelve [{id, titulo, ruta, score, extracto}] "
                      "o [] si nada es relevante. Cita cada dato con su [id].",
                      _obj({"query": _str("Qué buscar"), "k": {"type": "integer", "description": "1-10 (por defecto 3)"},
                            "max_tokens": {"type": "integer", "description": "Presupuesto total (por defecto 600)"}}, ["query"]),
                      _t_search, read_only=True, category="documents"))
    reg.register(Tool("read_doc_chunk", "Lee completo un fragmento devuelto por search_docs.",
                      _obj({"id": _str("id del fragmento, p. ej. d1a2b3c4"),
                            "max_tokens": {"type": "integer", "description": "Por defecto 800"}}, ["id"]),
                      _t_read, read_only=True, category="documents"))
