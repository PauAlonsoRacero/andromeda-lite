"""
skills.py — Andromeda Skills (Pro).

  GET  /api/skills            → lista de skills descubiertas
  GET  /api/skills/{id}        → detalle de una skill (incluye el cuerpo)
  POST /api/skills/reload      → re-escanea config/skills/ en caliente
  GET  /api/skills/match?q=    → qué skill(s) activaría un prompt dado (debug)
  GET  /api/skills/errors      → skills inválidas (archivo, campo, motivo)
  POST /api/skills/validate    → valida una carpeta ({path}) o un .zip ({zip_base64}) sin instalar
  POST /api/skills/import      → instala un .zip ({zip_base64}) (no pisa; los scripts NO se activan)
  GET  /api/skills/{id}/export → descarga la skill como .zip portable (NEW-40: con andromeda-plugin.json de integridad)
  GET  /api/skills/trust/keys  → claves de publicantes de confianza (NEW-60)
  POST /api/skills/trust/keys  → añade una clave {key_id, publisher, public_key, expires_at?}
  POST /api/skills/trust/keys/{key_id}/revoke → revoca una clave
"""
from __future__ import annotations

from pathlib import Path

from app.platform_support import paths as _paths
from app.skills.verified import is_verified
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

router = APIRouter()


def _registry(request: Request):
    return getattr(request.app.state, "skill_registry", None)


@router.get("")
async def list_skills(request: Request) -> JSONResponse:
    reg = _registry(request)
    if reg is None:
        return JSONResponse(status_code=503, content={"error": "Skills no disponibles"})
    return JSONResponse(content={"skills": reg.list_skills(), "loading": bool(getattr(request.app.state, "skills_loading", False))})


@router.get("/match")
async def match_skills(request: Request, q: str = "") -> JSONResponse:
    reg = _registry(request)
    if reg is None:
        return JSONResponse(status_code=503, content={"error": "Skills no disponibles"})
    hits = reg.match(q, k=3)
    return JSONResponse(content={"query": q, "matched": [
        {"id": s.id, "name": s.name} for s in hits]})


@router.get("/errors")
async def skill_errors(request: Request) -> JSONResponse:
    reg = _registry(request)
    if reg is None:
        return JSONResponse(status_code=503, content={"error": "Skills no disponibles"})
    return JSONResponse(content={"errors": reg.load_errors})


def _zip_from(data: dict) -> bytes | None:
    import base64
    z = data.get("zip_base64")
    if not isinstance(z, str):
        return None
    from app.skills import spec as _spec
    if len(z) > _spec.ZIP_MAX_TOTAL * 4 // 3 + 4:                 # SEC-05: tope ANTES de decodificar y de abrir el zip
        raise _ZipTooLarge()
    try:
        datos = base64.b64decode(z, validate=True)
    except ValueError:
        return b""
    if len(datos) > _spec.ZIP_MAX_TOTAL:
        raise _ZipTooLarge()
    return datos


class _ZipTooLarge(Exception):
    pass


def _demasiado_grande() -> JSONResponse:
    return JSONResponse(status_code=413, content={"error": "el .zip es demasiado grande", "error_key": "err.body_too_large"})


@router.post("/validate")
async def validate_skill(request: Request) -> JSONResponse:
    """Vista previa antes de activar: JSON {zip_base64} o {path} (carpeta local). No instala nada."""
    from pathlib import Path

    from app.skills import spec
    try:
        data = await request.json()
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return JSONResponse(status_code=400, content={"error": "envía {\"zip_base64\": …} o {\"path\": carpeta}"})
    try:
        raw = _zip_from(data)
    except _ZipTooLarge:
        return _demasiado_grande()
    if raw is not None:
        return JSONResponse(content=spec.inspect_zip(raw))
    ruta = Path(str(data.get("path", ""))).expanduser()
    if not ruta.is_dir():
        return JSONResponse(status_code=400, content={"error": "la carpeta no existe"})
    return JSONResponse(content=spec.validate_folder(ruta))


@router.post("/import")
async def import_skill(request: Request) -> JSONResponse:
    from app.skills import spec
    reg = _registry(request)
    if reg is None:
        return JSONResponse(status_code=503, content={"error": "Skills no disponibles"})
    try:
        data = await request.json()
    except ValueError:
        data = None
    try:
        raw = _zip_from(data) if isinstance(data, dict) else None
    except _ZipTooLarge:
        return _demasiado_grande()
    if not raw:
        return JSONResponse(status_code=400, content={"error": "envía {\"zip_base64\": …} con un .zip válido"})
    from app.skills import importer
    info = importer.inspect(raw, _known_tools())             # P65: clasificación por componente, sin ejecutar nada
    if not info["ok"] or info["classification"]["class"] == "bloqueado":
        return JSONResponse(status_code=400, content={"error": "; ".join(info.get("errors") or info["classification"]["reasons"]),
                                                      "preview": info})
    from app.skills import integrity
    info["integrity"] = _integrity_of(raw, info)              # NEW-60: firma e integridad (procedencia, nunca permisos)
    if info["integrity"]["status"] in integrity.BLOCK:
        return JSONResponse(status_code=400, content={"error": "paquete rechazado (" + info["integrity"]["status"] + "): "
                                                      + "; ".join(info["integrity"]["problems"][:3]), "preview": info})
    anterior = reg.skills.get(info["name"]) if reg.user_skills_dir and (reg.user_skills_dir / info["name"]).is_dir() else None
    if anterior is not None:                                  # NEW-41: actualización → qué amplía respecto a lo instalado
        info["update_review"] = importer.update_review(anterior, info.get("policy") or {}, old_origin=reg.origin_of(anterior.id),
                                                       new_integrity=info["integrity"], new_tools=info.get("allowed_tools") or [])
    if data.get("inspect_only"):
        return JSONResponse(content={"installed": False, "preview": info})
    replace = bool(data.get("replace")) and anterior is not None
    if replace and info.get("update_review") and not data.get("accept_review"):
        return JSONResponse(status_code=409, content={"status": "pending_review", "review": info["update_review"], "preview": info,
                                                      "error_key": "err.skill_review_needed"})
    try:
        # NEW-111/112: una skill ajena entra «pendiente»: ni se activa sola ni la carga el modelo hasta que una persona la revisa
        # (POST /api/skills/user/{id}/review) Y pasa el gate de evals con este SKILL.md (eval/skills_gate.py --record).
        _rev = "accepted" if replace and data.get("accept_review") else "pending"
        sk = reg.install_zip(raw, replace=replace, origin={"origin": "imported", "sha256": info["sha256"], "review": _rev,
                                                          **{k: info["integrity"][k] for k in ("status", "publisher", "key_id")}})
    except (ValueError, RuntimeError) as exc:
        return JSONResponse(status_code=409, content={"error": str(exc)})
    prov = importer.record_provenance(_data_dir(), sk.id, info["sha256"], str(data.get("source") or "archivo .zip"),
                                      info["classification"]["class"])
    return JSONResponse(content={"installed": True, "updated": replace, "id": sk.id, "scripts": info["scripts"], "scripts_enabled": False,
                                 "review": sk.metadata.get("andromeda-review", "accepted"),
                                 "warning": info["warning"], "classification": info["classification"], "provenance": prov,
                                 "integrity": info["integrity"], "policy": info.get("policy")})


def _integrity_of(raw: bytes, info: dict) -> dict:
    from app.skills import integrity
    try:
        m, err = integrity.read_manifest_from_zip(raw, info["name"])
    except Exception:                                        # noqa: BLE001 — ya inspeccionado; por si acaso
        m, err = None, "no se pudo leer el manifiesto"
    if err:
        return {"status": "invalid", "problems": [err], "publisher": None, "key_id": None}
    actual = {k: v for k, v in (info.get("hashes") or {}).items() if k != integrity.MANIFEST_FILE}
    return integrity.verify(m, actual, integrity.TrustStore(_data_dir()), name=info["name"])


def _known_tools() -> set[str]:
    try:
        from app.control_plane.tool_registry import build_registry
        return set(build_registry(run_command=True, vision=True, images=True, patch=True)._tools)
    except Exception:                                        # noqa: BLE001
        return set()


# ── ECO-02: router contextual, exclusiones y explicación ─────────────────────
def _excl(request: Request):
    from app.skills.router import SkillExclusions
    return SkillExclusions(_data_dir())


@router.get("/route")
async def route_skills(request: Request, q: str = "", conv: str = "", project: str = "", mode: str = "", max_skills: int = 1) -> JSONResponse:
    """Qué skills se activarían con este mensaje y POR QUÉ (términos coincidentes, tokens, exclusiones). No ejecuta nada."""
    reg = _registry(request)
    if reg is None:
        return JSONResponse(status_code=503, content={"error": "Skills no disponibles"})
    from app.skills.router import route
    d = route(reg, q, mode=mode or None, excluded=_excl(request).excluded_for(conv=conv or None, project=project or None), max_skills=max_skills)
    return JSONResponse(content=d.as_dict())


@router.get("/exclusions")
async def get_exclusions(request: Request, conv: str = "", project: str = "") -> JSONResponse:
    return JSONResponse(content={"excluded": sorted(_excl(request).excluded_for(conv=conv or None, project=project or None))})


@router.post("/exclusions")
async def set_exclusion(request: Request) -> JSONResponse:
    """{scope: global | session:<id> | project:<id>, skill, excluded}: la skill deja de activarse SOLA en ese ámbito (/nombre sigue valiendo)."""
    body = await request.json()
    try:
        _excl(request).set(str(body.get("scope") or ""), str(body.get("skill") or ""), bool(body.get("excluded", True)))
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})
    return JSONResponse(content={"ok": True})


# ── NEW-60: claves de confianza de publicantes (procedencia; nunca permisos) ───────────────────────────────
def _trust():
    from app.skills.integrity import TrustStore
    return TrustStore(_data_dir())


@router.get("/trust/keys")
async def trust_keys(request: Request) -> JSONResponse:
    """Claves Ed25519 de publicantes en las que confías, con estado ok | expired | revoked."""
    return JSONResponse(content={"keys": _trust().list()})


@router.post("/trust/keys")
async def trust_add(request: Request) -> JSONResponse:
    """{key_id, publisher, public_key (base64, 32 bytes), expires_at?}. Solo la persona añade claves; no hay alta automática."""
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        return JSONResponse(status_code=400, content={"error_key": "err.bad_json"})
    try:
        k = _trust().add(str(body.get("key_id") or ""), str(body.get("publisher") or ""), str(body.get("public_key") or ""),
                         expires_at=float(body["expires_at"]) if body.get("expires_at") else None)
    except (ValueError, TypeError) as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})
    return JSONResponse(content={"ok": True, "key": k})


@router.post("/trust/keys/{key_id}/revoke")
async def trust_revoke(request: Request, key_id: str) -> JSONResponse:
    """Revoca una clave: lo firmado con ella deja de instalarse (y de actualizarse). Irreversible para ese key_id."""
    try:
        body = await request.json()
    except ValueError:
        body = {}
    try:
        k = _trust().revoke(key_id, str((body or {}).get("reason") or "") if isinstance(body, dict) else "")
    except KeyError:
        return JSONResponse(status_code=404, content={"error": "clave desconocida"})
    return JSONResponse(content={"ok": True, "key": k})


@router.get("/{skill_id}/export")
async def export_skill(request: Request, skill_id: str) -> Response:
    reg = _registry(request)
    if reg is None:
        return JSONResponse(status_code=503, content={"error": "Skills no disponibles"})
    try:
        data = reg.export_zip(skill_id)
    except KeyError:
        return JSONResponse(status_code=404, content={"error": "Skill no encontrada"})
    except ValueError as exc:                                 # NEW-40: un paquete nunca lleva credenciales
        return JSONResponse(status_code=422, content={"error": str(exc)})
    return Response(content=data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{skill_id}.zip"'})


@router.post("/reload")
async def reload_skills(request: Request) -> JSONResponse:
    reg = _registry(request)
    if reg is None:
        return JSONResponse(status_code=503, content={"error": "Skills no disponibles"})
    n = reg.reload()
    return JSONResponse(content={"reloaded": True, "count": n})


@router.get("/{skill_id}")
async def get_skill(request: Request, skill_id: str) -> JSONResponse:
    reg = _registry(request)
    if reg is None:
        return JSONResponse(status_code=503, content={"error": "Skills no disponibles"})
    sk = reg.get(skill_id)
    if sk is None:
        return JSONResponse(status_code=404, content={"error": "Skill no encontrada"})
    return JSONResponse(content={"id": sk.id, "name": sk.name, "description": sk.description,
                                 "specialists": sk.specialists, "body": sk.body,
                                 "allowed_tools": sk.allowed_tools, "files": sk.files, "has_scripts": sk.has_scripts,
                                 "warnings": sk.warnings, "license": sk.license, "compatibility": sk.compatibility,
                                 "required_tools": sk.required_tools, "permissions": sk.permissions,
                                 "verified": is_verified(sk.id, Path(sk.path).parent),
                                 "user_created": sk.user_created})


@router.post("/user")
async def create_user_skill(request: Request) -> JSONResponse:
    """Crea o actualiza una skill propia del usuario."""
    reg = _registry(request)
    if reg is None:
        return JSONResponse(status_code=503, content={"error": "Skills no disponibles"})
    body = await request.json()
    try:
        sk = reg.save_user_skill(
            skill_id=body.get("id") or body.get("name", ""),
            name=body.get("name", ""),
            description=body.get("description", ""),
            body=body.get("body", ""),
            triggers=body.get("triggers", ""),
        )
    except (ValueError, RuntimeError) as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})
    return JSONResponse(content={"saved": True, "id": sk.id, "name": sk.name})


@router.post("/user/{skill_id}/review")
async def review_skill(skill_id: str, request: Request) -> JSONResponse:
    """NEW-111: la persona acepta o rechaza una skill importada ({accept: bool}). Aceptar no basta para que se active sola: además tiene
    que haber pasado el gate de evals (NEW-112) con el SKILL.md actual. No concede herramientas ni red (siguen siendo solicitudes)."""
    from app.skills.loader import file_sha, review_state, set_review
    reg = _registry(request)
    if reg is None or reg.user_skills_dir is None:
        return JSONResponse(status_code=503, content={"error": "Skills no disponibles"})
    try:
        body = await request.json()
    except ValueError:
        body = {}
    sk = reg.skills.get(skill_id)
    if sk is None or not isinstance(body, dict):
        return JSONResponse(status_code=404, content={"error": "skill no encontrada"})
    o = set_review(reg.user_skills_dir, skill_id, review="accepted" if body.get("accept") is True else "rejected")
    if o is None:
        return JSONResponse(status_code=400, content={"error": "la skill no tiene origen importado que revisar"})
    reg.reload()
    md = Path(sk.path)
    estado = review_state(o, md)
    pend = [] if estado == "accepted" else (["review"] if o.get("review") != "accepted" else ["gate"])
    return JSONResponse(content={"id": skill_id, "review": o["review"], "active": estado == "accepted", "pending": pend,
                                 "sha256": file_sha(md),
                                 "gate_command": f"python -m eval.skills_gate --skill {skill_id} --user-dir <datos>/user_skills --record"})


@router.get("/user/{skill_id}/history")
async def skill_history(request: Request, skill_id: str) -> JSONResponse:
    """Versiones anteriores de una skill propia (solo SKILL.md)."""
    reg = _registry(request)
    if reg is None:
        return JSONResponse(status_code=503, content={"error": "Skills no disponibles"})
    return JSONResponse(content={"versions": reg.history(skill_id)})


@router.post("/user/{skill_id}/restore")
async def restore_skill(request: Request, skill_id: str) -> JSONResponse:
    """Vuelve a una versión anterior (la actual se guarda antes)."""
    reg = _registry(request)
    if reg is None:
        return JSONResponse(status_code=503, content={"error": "Skills no disponibles"})
    body = await request.json()
    try:
        sk = reg.restore_version(skill_id, str((body or {}).get("version", "")))
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})
    return JSONResponse(content={"restored": True, "id": sk.id})


@router.delete("/user/{skill_id}")
async def delete_user_skill(request: Request, skill_id: str) -> JSONResponse:
    """Borra una skill del usuario (las de fábrica no se pueden borrar)."""
    reg = _registry(request)
    if reg is None:
        return JSONResponse(status_code=503, content={"error": "Skills no disponibles"})
    sk = reg.get(skill_id)
    if sk and not sk.user_created:
        return JSONResponse(status_code=403,
                            content={"error": "Las skills de fábrica no se pueden borrar", "error_key": "err.invalid_request"})
    return JSONResponse(content={"deleted": reg.delete_user_skill(skill_id)})


# ── Fase 4.4: crear desde una conversación y skills sugeridas (nada se guarda ni se activa sin aprobación) ──
def _data_dir():
    import os
    from pathlib import Path
    return _paths.data_dir()


async def _json(request: Request) -> dict:
    try:
        d = await request.json()
    except ValueError:
        d = None
    return d if isinstance(d, dict) else {}


@router.post("/draft")
async def draft_skill(request: Request) -> JSONResponse:
    """Borrador editable deducido del registro de eventos de la conversación. NO guarda nada."""
    from app.eventlog import get_eventlog
    from app.skills import drafts
    b = await _json(request)
    conv = str(b.get("conv") or "")[:128]
    evs = get_eventlog(_data_dir()).events(conv, limit=5000) if conv else []
    d = drafts.draft_from_events(evs, title=str(b.get("name") or ""), first_request=str(b.get("request") or ""))
    d["problems"] = drafts.validate_draft(d["name"], d["description"], d["body"], drafts.known_tool_names())
    return JSONResponse(d)


@router.post("/draft/check")
async def check_draft(request: Request) -> JSONResponse:
    from app.skills import drafts
    b = await _json(request)
    p = drafts.validate_draft(str(b.get("name", "")), str(b.get("description", "")), str(b.get("body", "")), drafts.known_tool_names())
    return JSONResponse({"valid": not p, "problems": p})


@router.post("/from-conversation")
async def save_from_conversation(request: Request) -> JSONResponse:
    """Único camino de guardado de una skill creada desde una conversación: exige `approved: true` y pasa la validación."""
    from app.skills import drafts
    reg = _registry(request)
    if reg is None:
        return JSONResponse(status_code=503, content={"error": "Skills no disponibles"})
    b = await _json(request)
    try:
        sk = drafts.save_approved(reg, str(b.get("name", "")), str(b.get("description", "")), str(b.get("body", "")), b.get("approved"),
                                  drafts.known_tool_names())
    except PermissionError as exc:
        return JSONResponse(status_code=403, content={"error": str(exc)})
    except (ValueError, RuntimeError) as exc:
        return JSONResponse(status_code=400, content={"error": str(exc), "problems": str(exc).split("; ")})
    return JSONResponse({"saved": True, "id": sk.id, "origin": "conversation", "auto_activation": False})


@router.post("/suggest")
async def suggest_skills(request: Request) -> JSONResponse:
    """0–3 skills que podrían servir, con motivo. No activa nada."""
    from app.skills import drafts
    reg = _registry(request)
    if reg is None:
        return JSONResponse(status_code=503, content={"error": "Skills no disponibles"})
    b = await _json(request)
    prefs = drafts.SuggestPrefs(_data_dir() / "skill_suggest.json")
    conv = str(b.get("conv") or "")[:128]
    items = drafts.suggest(reg.skills, str(b.get("text", ""))[:4000], file_types=[str(x)[:10] for x in (b.get("file_types") or [])][:10],
                           mcp=[str(x)[:60] for x in (b.get("mcp") or [])][:10], blocked=prefs.blocked(conv))
    return JSONResponse({"suggestions": items, "auto_activated": False})


@router.post("/suggest/dismiss")
async def dismiss_suggestion(request: Request) -> JSONResponse:
    from app.skills import drafts
    b = await _json(request)
    sid = str(b.get("id", ""))[:80]
    if not sid:
        return JSONResponse(status_code=400, content={"error": "falta id"})
    drafts.SuggestPrefs(_data_dir() / "skill_suggest.json").dismiss(sid, str(b.get("conv") or "")[:128], never=bool(b.get("never")))
    return JSONResponse({"ok": True})
