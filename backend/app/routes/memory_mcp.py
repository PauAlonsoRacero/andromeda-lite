"""routes/memory_mcp.py — NEW-32: la memoria como fuente para clientes MCP, con autenticación por cliente.

Gestión (la persona, desde la interfaz; no hay herramienta del agente que llegue aquí):
  GET    /api/memory-mcp/clients               → clientes (sin tokens)
  POST   /api/memory-mcp/clients {name, projects[], include_global, max_results, can_propose} → {client, token} (token UNA vez)
  DELETE /api/memory-mcp/clients/{id}          → revocar (inmediato)
  GET    /api/memory-mcp/audit                 → últimas consultas (sin texto)
Para el cliente (cabecera `X-Andromeda-Mcp-Client: <token>`; el servidor stdio `andromeda mcp-serve --client-token` la pone):
  POST   /api/memory-mcp/query {query, project?, limit?}  → contrato NEW-22 (found/no_match/skipped/unavailable/partial)
  POST   /api/memory-mcp/wiki  {query, project?, limit?}  → páginas publicadas de la wiki (NEW-36) con sus fuentes
  POST   /api/memory-mcp/propose {text}                    → propuesta PENDIENTE de aprobación (nunca escribe en la memoria)

Nunca devuelve contenido de un ámbito no autorizado: un proyecto ajeno es 403 sin cuerpo; lo global solo con `include_global`.
El backend solo escucha en local salvo que la persona lo cambie (configuración general, no esta ruta).
"""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.platform_support import paths as _paths

router = APIRouter()
HEADER = "X-Andromeda-Mcp-Client"


def _cs():
    from app.memory.mcp_clients import ClientStore
    return ClientStore(_paths.data_dir())


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except ValueError:
        return {}
    return b if isinstance(b, dict) else {}


def _deny(status: int, key: str, scope: str = "", qref: str = "") -> JSONResponse:
    from app.memory.recall import RecallResult
    rr = RecallResult("unavailable", [], key.split(".")[-1], scope or "none", qref, False, False)
    return JSONResponse(status_code=status, content={**rr.as_dict(), "error_key": key})


@router.get("/clients")
async def clients_list() -> JSONResponse:
    return JSONResponse({"clients": _cs().list()})


@router.post("/clients")
async def clients_create(request: Request) -> JSONResponse:
    b = await _body(request)
    try:
        c, token = _cs().create(b.get("name") or "", projects=b.get("projects") or [], include_global=bool(b.get("include_global")),
                                max_results=b.get("max_results", 5), can_propose=bool(b.get("can_propose")))
    except ValueError as exc:
        return JSONResponse(status_code=422, content={"error_key": "err.invalid_request", "detail": str(exc)})
    return JSONResponse({"client": c, "token": token})


@router.delete("/clients/{cid}")
async def clients_revoke(cid: str) -> JSONResponse:
    ok = _cs().revoke(cid)
    return JSONResponse(status_code=200 if ok else 404, content={"revoked": ok, **({} if ok else {"error_key": "err.not_found"})})


@router.get("/audit")
async def audit(limit: int = 200) -> JSONResponse:
    return JSONResponse({"entries": _cs().audit_entries(max(1, min(int(limit), 1000)))})


def _client_and_scope(request: Request, b: dict, op: str):
    """(cliente, ámbito, None) o (None, None, respuesta de error)."""
    from app.memory.recall import query_ref
    cs = _cs()
    cl = cs.authenticate(request.headers.get(HEADER))
    qref = query_ref(str(b.get("query") or ""))
    if cl is None:
        return None, None, _deny(401, "err.mcp_client_unauthorized", qref=qref)
    project = str(b.get("project") or "") or None
    scope = cs.scope_for(cl, project)
    if scope is None:
        cs.audit(cl["id"], op, f"project:{project}" if project else "global", "denied", 0, qref)
        return None, None, _deny(403, "err.mcp_scope_denied", qref=qref)
    return cl, scope, None


def _limit(b: dict, cl: dict) -> int:
    try:
        k = int(b.get("limit") or cl["max_results"])
    except (TypeError, ValueError):
        k = cl["max_results"]
    return max(1, min(k, cl["max_results"]))


@router.post("/query")
async def query(request: Request) -> JSONResponse:
    from app.memory.recall import RecallResult, query_ref, recall_status
    from app.memory.structure import es_sensible
    b = await _body(request)
    cl, scope, err = _client_and_scope(request, b, "query")
    if err is not None:
        return err
    q = str(b.get("query") or "")
    qref = query_ref(q)
    alcance = None if scope == "global" else scope
    if b.get("incognito"):                                   # una consulta en incógnito no toca la memoria
        rr = RecallResult("skipped", [], "incognito", scope, qref, False, False)
    else:
        store = getattr(request.app.state, "memory_store", None)
        if store is None:
            rr = RecallResult("unavailable", [], "store_missing", scope, qref, False, True)
        else:
            try:
                rr = await recall_status(store, q, k=_limit(b, cl), scope=alcance)
            except Exception:                                # noqa: BLE001
                rr = RecallResult("unavailable", [], "query_failed", scope, qref, False, True)
    # sin temas sensibles (clientes externos) y nunca filas de otro ámbito, aunque un almacén de prueba las devolviera
    from app.memory.store import _scope_visible
    items = [r for r in rr.items if not es_sensible(str(r.get("content", ""))) and _scope_visible(r.get("scope"), alcance)]
    items = [{k: r.get(k) for k in ("id", "content", "created_at", "event_date", "belief", "origin", "source", "scope")}
             for r in items[:_limit(b, cl)]]
    _cs().audit(cl["id"], "query", scope, rr.status, len(items), qref)
    return JSONResponse({**rr.meta(), "count": len(items), "results": items, "explain": rr.explain()})


@router.post("/wiki")
async def wiki(request: Request) -> JSONResponse:
    from app.memory import wiki as wk
    from app.memory.recall import query_ref
    b = await _body(request)
    cl, scope, err = _client_and_scope(request, b, "wiki")
    if err is not None:
        return err
    rr = wk.search(_paths.data_dir(), str(b.get("query") or ""), scope=scope, k=_limit(b, cl),
                   chat_store=getattr(request.app.state, "chat_store", None))
    _cs().audit(cl["id"], "wiki", scope, rr.status, len(rr.items), query_ref(str(b.get("query") or "")))
    return JSONResponse(rr.as_dict())


@router.post("/propose")
async def propose(request: Request) -> JSONResponse:
    from app.memory.pending import PendingStore
    b = await _body(request)
    cs = _cs()
    cl = cs.authenticate(request.headers.get(HEADER))
    if cl is None:
        return _deny(401, "err.mcp_client_unauthorized")
    if not cl.get("can_propose") or not cl.get("include_global"):
        cs.audit(cl["id"], "propose", "global", "denied")
        return _deny(403, "err.mcp_scope_denied")
    texto = " ".join(str(b.get("text") or "").split())
    if not 4 <= len(texto) <= 500:
        return JSONResponse(status_code=422, content={"error_key": "err.invalid_request"})
    it = PendingStore(_paths.data_dir()).add("notas/mcp", texto, f"mcp:{cl['name']}"[:80], origin="mcp")
    cs.audit(cl["id"], "propose", "global", "pending", 1)
    return JSONResponse({"pending": True, "id": it["id"]})
