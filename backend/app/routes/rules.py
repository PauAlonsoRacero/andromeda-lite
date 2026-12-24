"""routes/rules.py — NEW-43: reglas en lenguaje llano → política declarativa, con traducción visible y confirmación.

POST /api/rules/compile {text}       → traducción, regla compilada, huella, conflictos, avisos y ejemplos (NO guarda nada)
POST /api/rules {text, fingerprint}  → activa SOLO si la huella es la de la traducción mostrada y no hay conflictos (409 si los hay)
GET  /api/rules                      → reglas activas e inactivas
PATCH /api/rules/{id} {enabled}      → activar o desactivar
DELETE /api/rules/{id}
POST /api/rules/test {text|id, cases:[{tool, args, expect, at?}]} → pruebas por regla (el mismo evaluador determinista)

Ninguna herramienta del agente expone estas rutas: activar una regla es una decisión de la persona desde la interfaz.
"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from app.security import plain_rules
from app.routes.agent import _data_dir

router = APIRouter()


def _store() -> plain_rules.RuleStore:
    return plain_rules.RuleStore(_data_dir())


def _decl_tools() -> dict:
    try:
        from app.security import policy_decl
        return dict((policy_decl.load_file(_data_dir() / "policy.yaml") or policy_decl.DeclPolicy()).tools)
    except Exception:                                    # noqa: BLE001 — policy.yaml roto: sin comparación (lo avisa el pipeline)
        return {}


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except ValueError:
        raise HTTPException(400, "cuerpo JSON no válido") from None
    if not isinstance(b, dict):
        raise HTTPException(400, "se esperaba un objeto")
    return b


@router.post("/compile")
async def compile_(request: Request) -> JSONResponse:
    b = await _body(request)
    c = plain_rules.compile_rule(str(b.get("text") or ""))
    out = c.as_dict()
    if c.ok:
        cf, warn = plain_rules.conflicts(c.rule, _store().list(), _decl_tools())
        out.update(conflicts=cf, warnings=warn, examples=plain_rules.examples(c.rule))
    return JSONResponse(out)


@router.get("")
def list_rules() -> JSONResponse:
    return JSONResponse({"rules": _store().list()})


@router.post("")
async def add_rule(request: Request) -> JSONResponse:
    b = await _body(request)
    try:
        item = _store().add(str(b.get("text") or ""), str(b.get("fingerprint") or ""), _decl_tools(), approved_by="human", via="ui")
    except plain_rules.RuleError as exc:
        msg = str(exc)
        raise HTTPException(409 if "contradice" in msg else 400, msg) from exc
    return JSONResponse({"rule": item})


@router.patch("/{rid}")
async def toggle_rule(rid: str, request: Request) -> JSONResponse:
    b = await _body(request)
    if not _store().set_enabled(rid, bool(b.get("enabled"))):
        raise HTTPException(404, "regla no encontrada")
    return JSONResponse({"ok": True})


@router.delete("/{rid}")
def delete_rule(rid: str) -> JSONResponse:
    if not _store().remove(rid):
        raise HTTPException(404, "regla no encontrada")
    return JSONResponse({"ok": True})


@router.post("/test")
async def test_rule(request: Request) -> JSONResponse:
    """Pruebas por regla: cada caso {tool, args, expect: deny|ask|allow, at?: "2026-11-21T23:00"}. allow = la regla no se opone."""
    b = await _body(request)
    if b.get("id"):
        hit = next((r for r in _store().list() if r.get("id") == b["id"]), None)
        if hit is None:
            raise HTTPException(404, "regla no encontrada")
        rule = hit["rule"]
    else:
        c = plain_rules.compile_rule(str(b.get("text") or ""))
        if not c.ok:
            raise HTTPException(400, c.clarify)
        rule = c.rule
    out = []
    for case in (b.get("cases") or [])[:50]:
        if not isinstance(case, dict) or not isinstance(case.get("tool"), str):
            continue
        at = None
        if case.get("at"):
            try:
                at = datetime.fromisoformat(str(case["at"]))
            except ValueError:
                raise HTTPException(400, f"fecha no válida: {case['at']}") from None
        acc, _ = plain_rules.verdict([{"rule": rule, "text": b.get("text") or b.get("id")}], case["tool"], case.get("args") or {}, at)
        got = acc or "allow"
        out.append({"tool": case["tool"], "expect": case.get("expect"), "got": got, "ok": case.get("expect") in (None, got)})
    return JSONResponse({"rule": rule, "results": out, "ok": all(r["ok"] for r in out)})
