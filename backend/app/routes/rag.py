"""
rag.py — RAG local de Andromeda Pro.

  POST   /api/rag/documents      → indexar {id, text, meta?}
  GET    /api/rag/query?q=&k=    → top-k chunks relevantes
  DELETE /api/rag/documents/{id} → des-indexar
  GET    /api/rag/stats          → tamaño del índice
"""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

router = APIRouter()


def _index(request: Request):
    return getattr(request.app.state, "rag_index", None)


@router.post("/documents")
async def index_document(request: Request) -> JSONResponse:
    idx = _index(request)
    if idx is None:
        return JSONResponse(status_code=503, content={"error": "RAG no disponible"})
    body = await request.json()
    doc_id = (body.get("id") or "").strip()
    text = body.get("text") or ""
    if not doc_id or not text.strip():
        return JSONResponse(status_code=400, content={"error": "Se requiere 'id' y 'text'"})
    n = idx.add_document(doc_id, text, meta=body.get("meta") or {})
    return JSONResponse(content={"indexed": True, "chunks": n, **idx.stats()})


@router.get("/query")
async def query(request: Request, q: str = "", k: int = 4) -> JSONResponse:
    """NEW-22: además de `results`, dice el estado de la consulta (found / no_match / skipped / unavailable) para que
    «no hay documentos» no se confunda con «no pude consultar el índice»."""
    from app.memory.recall import RecallResult, found_or_empty, query_ref
    idx = _index(request)
    qref = query_ref(q)
    if idx is None:
        rr = RecallResult("unavailable", [], "no_index", "documents", qref, False, True)
        return JSONResponse(status_code=503, content={"error": "RAG no disponible", **rr.meta(), "results": []})
    if not (q or "").strip():
        return JSONResponse(content={"query": q, **RecallResult("skipped", [], "empty_query", "documents", qref, False).meta(),
                                     "results": []})
    try:
        hits = idx.query(q, k=max(1, min(int(k or 4), 10)))
    except Exception:                                          # noqa: BLE001 — índice roto: no es «sin coincidencias»
        rr = RecallResult("unavailable", [], "query_failed", "documents", qref, False, True)
        return JSONResponse(content={"query": q, **rr.meta(), "results": []})
    results = [{"id": h["id"], "doc_id": h["doc_id"], "score": h["score"],
                "text": h["text"], "meta": h.get("meta", {})} for h in hits]
    rr = found_or_empty(results, scope="documents", qref=qref, complete=True,
                        reason="" if results or getattr(idx, "chunks", None) else "empty_corpus")
    return JSONResponse(content={"query": q, **rr.meta(), "results": results})


@router.delete("/documents/{doc_id}")
async def remove(request: Request, doc_id: str) -> JSONResponse:
    idx = _index(request)
    if idx is None:
        return JSONResponse(status_code=503, content={"error": "RAG no disponible"})
    n = idx.remove_document(doc_id)
    return JSONResponse(content={"removed_chunks": n, **idx.stats()})


@router.get("/stats")
async def stats(request: Request) -> JSONResponse:
    idx = _index(request)
    if idx is None:
        return JSONResponse(status_code=503, content={"error": "RAG no disponible"})
    return JSONResponse(content=idx.stats())


@router.get("/documents")
async def list_documents(request: Request) -> JSONResponse:
    """Lista de documentos indexados con nº de chunks y metadatos."""
    idx = _index(request)
    if idx is None:
        return JSONResponse(status_code=503, content={"error": "RAG no disponible"})
    docs: dict[str, dict] = {}
    for c in idx.chunks:
        d = docs.setdefault(c["doc_id"], {"id": c["doc_id"], "chunks": 0,
                                          "meta": c.get("meta") or {}})
        d["chunks"] += 1
    return JSONResponse(content={"documents": sorted(docs.values(), key=lambda d: d["id"])})
