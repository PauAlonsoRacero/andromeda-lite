"""resume_approval.py — AND-103: reanudar un trabajo del agente tras reiniciar, cuando la persona aprueba una acción pendiente.

Diseño: al empezar un trabajo (no incógnito) se guarda en el checkpoint del RunStore lo mínimo para reconstruir el bucle (`resume_request`:
la petición original, redactada). Tras reiniciar el backend, el run sigue en `waiting_approval` (RunStore.recover_after_restart) y aparece en
`JobManager.list` como «interrumpido con aprobación pendiente». Al aprobar (POST /jobs/{id}/approve) sin trabajo vivo:
  1. la decisión se persiste (approve_ex);
  2. se comprueba que se puede reconstruir con seguridad: la solicitud sigue vigente (TTL), su hash corresponde a su payload, el modelo
     sigue instalado y la carpeta de la sesión existe. Si no → el run pasa a `cancelled` con motivo y NO se ejecuta nada;
  3. se arranca un bucle NUEVO con el MISMO id y la petición original + un aviso de sistema con la acción aprobada. La herramienta solo se
     ejecuta si el modelo vuelve a pedir EXACTAMENTE esa acción (mismo id = huella): entonces `Job.approver` consume la aprobación (una sola
     vez, `claim_approved`); cualquier otra acción pide aprobación nueva. Una segunda decisión es `duplicate`.
Límite: el bucle rehace la conversación desde la petición original (no se guarda el historial intermedio de herramientas).
"""
from __future__ import annotations

import json

from fastapi import HTTPException
from fastapi.responses import JSONResponse

SPEC_KEYS = ("messages", "model", "mode", "folder_id", "project_id", "conv_id", "conversation_id", "ollama_url", "tool_mode", "permission_mode",
             "rules", "network", "sandbox", "enable_run_command", "enable_memory_write", "max_rounds", "max_tokens", "max_seconds", "profile",
             "persona", "app_mode", "code", "environment", "use_claude_files", "response_style", "style_custom", "user_instructions",
             "project_name", "project_instructions", "project_memory", "power", "auto_verify", "verify_command", "verify_retries", "project_mcp", "plan", "plan_fp", "max_skills")
MAX_SPEC_BYTES = 200_000


def remember(store, job_id: str, body: dict, *, incognito: bool) -> bool:
    """Guarda la petición original (redactada) en el checkpoint del run. Nunca en incógnito; nunca rompe el trabajo."""
    if store is None or incognito or not isinstance(body, dict):
        return False
    try:
        spec = {k: body[k] for k in SPEC_KEYS if k in body}
        if len(json.dumps(spec, default=str)) > MAX_SPEC_BYTES:
            return False
        if not store.start(job_id, project_id=str(body.get("project_id") or "") or None, kind="agent"):
            return False
        store.checkpoint(job_id, 1, {"resume_request": spec})
        return True
    except Exception:                                           # noqa: BLE001 — sin spec solo se pierde la reanudación (queda `unknown`)
        return False


def _spec(store, job_id: str) -> dict | None:
    cp = store.last_checkpoint(job_id) or {}
    s = cp.get("resume_request")
    return s if isinstance(s, dict) and isinstance(s.get("messages"), list) and s.get("model") else None


def _check(request, store, job_id: str, spec: dict | None, approval_id: str) -> tuple[str | None, dict | None]:
    """(motivo, aprobación). Motivo None = se puede reconstruir con seguridad."""
    from app.agent.mas_tasks import approval_args_hash
    if spec is None:
        return "resume_unavailable", None
    rs = store.resume_state(job_id) or {}
    ap = next((a for a in rs.get("approved", []) if a.get("approval_id") == approval_id), None)
    if ap is None:
        return "approval_expired", None                          # caducó (o ya se consumió) entre la decisión y ahora
    pl = ap.get("payload") or {}
    if approval_args_hash(ap["tool"], pl.get("args")) != ap["args_hash"]:
        return "approval_invalid", None                          # el payload guardado no es la acción aprobada
    reg = getattr(request.app.state, "registry", None)
    inst = getattr(reg, "available_models", None) if reg is not None else None
    if inst is not None:
        try:
            if str(spec["model"]) not in set(inst):
                return "model_changed", None
        except TypeError:
            pass
    if spec.get("folder_id"):
        try:
            from app.code.folders import FolderRegistry
            from app.platform_support.paths import data_dir as _data_dir
            FolderRegistry(_data_dir()).resolve(str(spec["folder_id"]))
        except Exception:                                        # noqa: BLE001 — carpeta desaparecida o no válida
            return "session_missing", None
    return None, ap


def effect_sink(store, job_id: str, *, incognito: bool = False):
    """Callback (herramienta, args) → anota en el checkpoint del run el efecto confirmado (huella, nunca los args). None sin RunStore/en incógnito."""
    if store is None or incognito or not job_id:
        return None
    from app.agent.mas_tasks import input_digest

    def _sink(tool: str, args) -> None:
        store.note_effect(job_id, tool, input_digest(args)[:12])
    return _sink


def loop_kwargs(store, job_id: str, resumed: bool, incognito: bool) -> dict:
    """Parámetros extra del AgentLoop: anotar efectos y, al reanudar, ledger de efectos activo para ese run aunque el env esté apagado."""
    seed = []
    if resumed and store is not None and not incognito:
        try:
            seed = [d for d in ((store.last_checkpoint(job_id) or {}).get("effects_done") or []) if isinstance(d, dict)]
        except Exception:                                        # noqa: BLE001 — sin checkpoint legible: sin semilla
            seed = []
    return {"effect_sink": effect_sink(store, job_id, incognito=incognito), "effect_ledger": bool(resumed and not incognito),
            "effect_seed": seed}


def _effects_text(store, job_id: str) -> str:
    done = (store.last_checkpoint(job_id) or {}).get("effects_done") or []
    items = [f"«{d.get('tool')}» (huella {d.get('fp')})" for d in done if isinstance(d, dict) and not str(d.get("tool", "")).endswith("#replay")][-40:]
    if not items:
        return ""
    return (" Herramientas con efecto YA ejecutadas en este trabajo antes de la pausa (nombre y huella de argumentos): " + ", ".join(items)
            + ". NO las repitas con los mismos argumentos sin una aprobación nueva de la persona; da por hecho su resultado.")


def _hint(ap: dict, effects: str = "") -> dict:
    pl = ap.get("payload") or {}
    args = json.dumps(pl.get("args"), ensure_ascii=False, default=str)[:1500]
    return {"role": "system", "content": (
        "[Reanudación tras reiniciar] El servicio se reinició mientras esperaba una aprobación. La persona APROBÓ esta acción: "
        f"herramienta «{ap['tool']}» con argumentos {args}. Continúa la tarea y, si aún procede, llama a esa herramienta con EXACTAMENTE "
        "esos argumentos (una sola vez); cualquier otra acción distinta pedirá aprobación nueva." + effects)}


async def resume(request, store, job_id: str, approval_id: str, start_fn) -> dict:
    """{ok, state, reason}. Falla cerrada: cualquier duda cancela el run con motivo."""
    spec = _spec(store, job_id)
    reason, ap = _check(request, store, job_id, spec, approval_id)
    if reason is None:
        try:
            resp = await start_fn(request, {**spec, "messages": [*spec["messages"], _hint(ap, _effects_text(store, job_id))]}, job_id)
            if getattr(resp, "status_code", 200) >= 400:
                reason = "resume_failed"
        except HTTPException:
            reason = "resume_failed"
        except Exception:                                        # noqa: BLE001
            reason = "resume_failed"
    if reason is not None:
        store.cancel_run(job_id, reason)
        return {"ok": False, "state": "expired" if reason in ("approval_expired", "approval_invalid") else "unknown", "reason": reason}
    return {"ok": True, "state": "approved", "reason": None}


async def handle_approve(request, jm, job_id: str, body, start_fn) -> JSONResponse:
    """Cuerpo de POST /jobs/{id}/approve (ver routes/agent.py)."""
    body = body if isinstance(body, dict) else {}
    allow = bool(body.get("allow", False))
    store = getattr(request.app.state, "run_store", None)
    jm.attach_store(store)                                        # AND-103: decisión durable (también tras reiniciar)
    rid = str(body.get("id", ""))
    job = jm.get(job_id)
    fut = job.pending.get(rid) if job else None
    live = fut is not None and not fut.done()
    h = body.get("args_hash")
    res = jm.approve_ex(job_id, rid, allow, scope="session" if allow and body.get("scope") == "session" else "once",
                        note=str(body.get("note") or "")[:300] if not allow else "",
                        args_hash=str(h) if isinstance(h, str) and h else None)
    if not res["ok"]:
        if res["state"] in ("expired", "mismatch", "invalidated"):
            raise HTTPException(409, "la aprobación caducó o no corresponde a la acción pedida")
        raise HTTPException(404, "no hay ninguna aprobación pendiente con ese id")
    if res["state"] == "duplicate" and getattr(jm.get(job_id), "status", "done") != "running":   # idempotente solo con el trabajo activo
        raise HTTPException(404, "no hay ninguna aprobación pendiente con ese id")
    if res["state"] == "approved" and not live and job is None and store is not None:     # AND-103: reinicio → reanudar
        r = await resume(request, store, job_id, rid, start_fn)
        if not r["ok"]:
            return JSONResponse(status_code=409, content={"success": False, "state": r["state"], "reason": r["reason"],
                                                          "error": "la aprobación caducó o no corresponde a la acción pedida"})
        return JSONResponse({"success": True, "state": "approved", "resumed": True})
    return JSONResponse({"success": True, "state": res["state"]})
