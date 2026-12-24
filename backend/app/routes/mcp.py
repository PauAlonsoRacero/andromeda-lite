"""
mcp.py — Endpoints de MCP de Andromeda.

GET  /api/mcp/status          → estado de todos los servidores MCP
GET  /api/mcp/tools           → lista de todas las herramientas disponibles
POST /api/mcp/call            → ejecutar una herramienta directamente
GET  /api/mcp/prompts         → prompts MCP por servidor (prompts/list)
POST /api/mcp/prompts/get     → prompts/get: borrador editable para el compositor (nunca se envía solo)
POST /api/mcp/reload          → reconectar todos los servidores
GET  /api/mcp/servers         → configuración de servidores
PUT  /api/mcp/servers/{id}    → habilitar/deshabilitar un servidor
"""

from app.platform_support.paths import bundle_config
import logging
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from app.ollama_resolver import ollama_url as _ollama_url

logger = logging.getLogger("andromeda.routes.mcp")
from app.mcp.directory import claude_directory as _claude_directory, directory_command


router = APIRouter()


@router.get("/status")
async def mcp_status(request: Request) -> JSONResponse:
    """Estado completo del sistema MCP."""
    manager = getattr(request.app.state, 'mcp_manager', None)
    if not manager:
        return JSONResponse(content={
            "enabled": False,
            "message": "MCP no inicializado",
            "total_tools": 0,
            "servers": {},
        })
    summary = manager.get_tools_summary()
    summary["enabled"] = True
    return JSONResponse(content=summary)


@router.get("/changes")
async def mcp_changes(request: Request) -> JSONResponse:
    """Herramientas MCP nuevas o cambiadas desde que se aprobaron (bloqueadas), con la diferencia."""
    manager = getattr(request.app.state, 'mcp_manager', None)
    if not manager:
        return JSONResponse(content={"servers": {}})
    st = manager.fingerprints()
    out = {}
    for sid, bloq in manager.blocked.items():
        if not bloq:
            continue
        items = st.pending(f"global/{sid}")
        for nombre, info in bloq.items():                     # P37/S36: descripciones en revisión, con sus motivos
            if info.get("kind") == "revisar":
                items[nombre] = {"kind": "revisar", "diff": info.get("diff", ""), "motivos": info.get("motivos", [])}
        out[sid] = items
    return JSONResponse(content={"servers": out})


@router.post("/changes/approve")
async def mcp_approve_change(request: Request) -> JSONResponse:
    """Reaprueba UNA herramienta tras ver la diferencia y la desbloquea."""
    from fastapi import HTTPException
    manager = getattr(request.app.state, 'mcp_manager', None)
    body = await request.json()
    if not isinstance(body, dict):                       # N3-028
        raise HTTPException(400, "el cuerpo debe ser un objeto JSON")
    sid, tool = str(body.get("server") or ""), str(body.get("tool") or "")
    if manager and (manager.blocked.get(sid, {}).get(tool) or {}).get("kind") == "revisar":   # P37/S36: descripción en revisión
        if manager.accept_review(sid, tool):
            return JSONResponse(content={"approved": True})
    fp = body.get("fp")                                   # V2-MCP-01: huella MOSTRADA al usuario (opcional, si viene debe coincidir)
    if fp is not None and not isinstance(fp, str):
        raise HTTPException(400, "fp debe ser texto")
    if not manager or not manager.approve_change(sid, tool, fp):
        raise HTTPException(404, "esa herramienta no está pendiente de aprobación")
    return JSONResponse(content={"approved": True})


@router.get("/tools")
async def list_tools(request: Request) -> JSONResponse:
    """Lista todas las herramientas MCP disponibles."""
    manager = getattr(request.app.state, 'mcp_manager', None)
    if not manager:
        return JSONResponse(content={"tools": [], "count": 0})

    tools = [t.to_dict() for t in manager.tools]
    return JSONResponse(content={"tools": tools, "count": len(tools)})


def _authorize_user_call(manager, tool_name: str, server_id, arguments: dict):
    """N3-003: primero se RESUELVE el destino (servidor + herramienta real); se autoriza ese objeto exacto y se ejecuta ese
    mismo par. Devuelve (sid, real, tool, respuesta_de_rechazo|None). Lo comparten /call, /tasks (NEW-03) y /apps (NEW-05)."""
    from app.security import permissions as _perm
    from app.execution.mcp_policy import riesgo_exacto
    sid, real = manager.resolve(tool_name, server_id)
    tool = manager.find_tool(sid, real) if sid else None
    if tool is None:
        return sid, real, None, JSONResponse(status_code=404, content={"error_key": "err.not_found"})
    riesgo, ann = riesgo_exacto(manager, sid, real, tool, arguments)
    nombre = real if sid == "builtin-fs" else f"{sid}__{real}"
    _dec = _perm.check(_perm.ToolCall("user", nombre, arguments, risk=riesgo, annotations=ann))
    if _dec.kind == "deny":                              # P6: solo la política (p. ej. solo lectura) frena al usuario
        return sid, real, tool, JSONResponse(status_code=403, content={"error": f"Bloqueado por tus ajustes de seguridad: {_dec.reason}"})
    if _dec.kind != "allow":                             # N3-002: `ask` (p. ej. policy.yaml) = pendiente de aprobación exacta; no se ejecuta
        return sid, real, tool, JSONResponse(status_code=409, content={"needs_approval": True, "digest": _dec.digest,
                                                                       "reason": _dec.reason, "risk": _dec.risk})
    return sid, real, tool, None


@router.post("/call")
async def call_tool(request: Request) -> JSONResponse:
    """
    Ejecuta una herramienta MCP directamente.
    Útil para testing y para la UI de Modelos.

    Body: {"tool": "read_file", "arguments": {"path": "/tmp/x"}, "server_id": null}
    """
    manager = getattr(request.app.state, 'mcp_manager', None)
    if not manager:
        return JSONResponse(status_code=503, content={"error_key": "err.mcp_unavailable"})

    body      = await request.json()
    if not isinstance(body, dict):                       # N3-028
        return JSONResponse(status_code=400, content={"error": "el cuerpo debe ser un objeto JSON"})
    tool_name = body.get("tool")
    arguments = body.get("arguments", {})
    server_id = body.get("server_id")
    if not tool_name or not isinstance(tool_name, str):
        return JSONResponse(status_code=400, content={"error_key": "err.tool_required"})
    if not isinstance(arguments, dict) or (server_id is not None and not isinstance(server_id, str)):
        return JSONResponse(status_code=400, content={"error": "arguments debe ser un objeto y server_id, texto"})

    sid, real, tool, denied = _authorize_user_call(manager, tool_name, server_id, arguments)
    if denied is not None:
        return denied

    result = await manager.call_tool(real, arguments, sid)

    return JSONResponse(content={
        "tool":      result.tool_name,
        "server_id": result.server_id,
        "content":   result.content,
        "text":      result.text,
        "is_error":  result.is_error,
        "error_msg": result.error_msg if result.is_error else None,
    })


@router.get("/prompts")
async def list_prompts(request: Request, refresh: bool = False) -> JSONResponse:
    """Prompts MCP (`prompts/list`) por servidor conectado, saneados. Solo lectura: listar no ejecuta nada."""
    manager = getattr(request.app.state, 'mcp_manager', None)
    if not manager:
        return JSONResponse(content={"supported": True, "servers": []})
    return JSONResponse(content={"supported": True, "servers": await manager.list_prompts(refresh=refresh)})


@router.post("/prompts/get")
async def get_prompt(request: Request) -> JSONResponse:
    """`prompts/get` → BORRADOR de texto para el compositor; nunca se envía solo. Body: {server, name, arguments, acknowledge_untrusted}.
    Servidor no verificado → 409 {needs_confirm} hasta que el usuario confirme."""
    from app.mcp import prompts as _pr
    manager = getattr(request.app.state, 'mcp_manager', None)
    if not manager:
        return JSONResponse(status_code=503, content={"error_key": "err.mcp_unavailable"})
    body = await request.json()
    if not isinstance(body, dict) or not isinstance(body.get("server"), str) or not isinstance(body.get("name"), str):
        return JSONResponse(status_code=400, content={"error": "server y name son obligatorios"})
    try:
        draft = await manager.get_prompt(body["server"], body["name"], body.get("arguments"),
                                         acknowledged=body.get("acknowledge_untrusted") is True)
    except _pr.NeedsConfirm as exc:
        return JSONResponse(status_code=409, content={"needs_confirm": True, "error": str(exc)})
    except _pr.PromptUnavailable as exc:
        return JSONResponse(status_code=404, content={"error": str(exc)})
    except _pr.PromptError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})
    return JSONResponse(content={"draft": draft})


@router.post("/chat")
async def mcp_chat(request: Request) -> JSONResponse:
    """
    Chat con acceso a herramientas MCP.
    El modelo decide qué herramientas usar y las ejecuta automáticamente.

    Body: {
        "prompt": "Lee el archivo README.md",
        "model": "<modelo instalado>",
        "specialist": "generalist"
    }
    """
    from app.control_plane.queries import complete_mcp_chat

    manager   = getattr(request.app.state, 'mcp_manager', None)
    registry  = request.app.state.registry
    settings  = request.app.state.settings

    if not manager or not manager.tools:
        return JSONResponse(status_code=503, content={
            "error": "MCP no disponible o sin herramientas. Habilita servidores en config/mcp_servers.yaml"
        })

    body          = await request.json()
    prompt        = body.get("prompt", "")
    specialist_id = body.get("specialist", "generalist")

    if not prompt:
        return JSONResponse(status_code=400, content={"error_key": "err.prompt_required"})

    try:
        specialist = registry.get_by_id(specialist_id)
        model_name = specialist.model_name
    except Exception:
        from app.providers import single_model
        model_name = single_model.get_active()
        if not model_name:
            return JSONResponse(status_code=409, content={"error_key": "err.no_model_available"})

    try:
        system_prompt = specialist.system_prompt
    except Exception:
        system_prompt = "Eres un asistente útil."

    response, tool_calls = await complete_mcp_chat(
        manager, log=getattr(request.app.state, "event_log", None), prompt=prompt,
        model=model_name, system_prompt=system_prompt, base_url=settings.ollama_base_url,
    )

    return JSONResponse(content={
        "response":   response,
        "tool_calls": tool_calls,
        "model":      model_name,
        "specialist": specialist_id,
    })


@router.post("/reload")
async def reload_mcp(request: Request) -> JSONResponse:
    """Reconecta todos los servidores MCP."""
    manager = getattr(request.app.state, 'mcp_manager', None)
    if not manager:
        return JSONResponse(status_code=503, content={"error_key": "err.mcp_not_ready"})

    await manager.shutdown()
    await manager.initialize()
    summary = manager.get_tools_summary()
    return JSONResponse(content={"success": True, **summary})


def _mcp_config_path(request: Request):
    """Ruta del YAML — robusta para binario (.app/.exe), Docker y desarrollo."""
    from pathlib import Path
    import sys as _sys
    cfg_path = getattr(getattr(request.app.state, "settings", None), 'mcp_servers_path', None)
    path = Path(cfg_path) if cfg_path else None
    if path and path.exists():
        return path
    candidates = []
    mp = getattr(_sys, "_MEIPASS", None)
    if mp:
        candidates.append(Path(mp) / "config" / "mcp_servers.yaml")
    if getattr(_sys, "frozen", False):
        candidates.append(Path(_sys.executable).resolve().parent / "config" / "mcp_servers.yaml")
    here = Path(__file__).resolve()
    candidates.append(here.parents[3] / "config" / "mcp_servers.yaml")  # <repo>/config
    candidates.append(Path("config/mcp_servers.yaml"))
    candidates.append(Path("/config/mcp_servers.yaml"))
    for cand in candidates:
        if cand.exists():
            return cand
    return path


def _keys_in_use(request: Request, excluding: str) -> set[str]:
    """Claves que necesita algún OTRO conector (catálogo o importado): esas no se borran al desinstalar uno."""
    import yaml
    from app.mcp import imported
    usadas: set[str] = set()
    path = _mcp_config_path(request)
    try:
        with path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        for sid, cfg in (data.get("servers") or {}).items():
            if sid != excluding:
                usadas |= set(cfg.get("requires_key") or [])
    except Exception:                                          # noqa: BLE001 — si no se puede leer, no se borra ninguna (falla seguro)
        return {"*"}
    for sid, s in imported.load()["servers"].items():
        if sid != excluding:
            usadas |= set(s.get("requires_key") or [])
    return usadas


def _requisito(cfg: dict) -> dict:
    from app.mcp import runtimes
    return runtimes.public_requirement(cfg)


@router.get("/servers")
async def list_servers(request: Request) -> JSONResponse:
    """
    Lista TODOS los servidores configurados en mcp_servers.yaml,
    con su estado enabled y si están conectados.
    """
    import yaml
    from pathlib import Path

    from app.security import secrets_store

    manager  = getattr(request.app.state, 'mcp_manager', None)
    path = _mcp_config_path(request)

    servers = []
    if path and path.exists():
        try:
            with path.open("r", encoding="utf-8") as f:
                data = __import__('app.mcp.state', fromlist=['apply']).apply(yaml.safe_load(f) or {})
            connected = {}
            if manager:
                summary = manager.get_tools_summary()
                connected = summary.get("servers", {})
            for sid, cfg in (data.get("servers", {}) or {}).items():
                conn = connected.get(sid, {})
                servers.append({
                    "id": sid,
                    "label": cfg.get("label", sid),
                    "enabled": cfg.get("enabled", False),
                    "description": cfg.get("description", ""),
                    "install": cfg.get("install", ""),
                    **_requisito(cfg),                             # CORE-02: needs (node|uv), runtime (etiqueta) e isolation
                    "requires_key": cfg.get("requires_key", []),
                    # Qué claves ya están configuradas, para que la UI muestre
                    # el estado real en vez de pedirlas siempre. Nunca se
                    # devuelve el valor de una clave, solo si existe.
                    "keys_status": secrets_store.status(cfg.get("requires_key", []) or []),
                    # SEC-03: de dónde sale cada clave ('store' | 'env' | None), sin el valor
                    "keys_source": {k: secrets_store.source_of(k) for k in cfg.get("requires_key", []) or []},
                    "stderr": manager.stderr_tail(sid) if manager is not None and hasattr(manager, "stderr_tail") else "",   # S29
                    "docs": cfg.get("docs", ""),
                    "category": cfg.get("category", ""),          # agrupación en «Conectores» (07/11)
                    "auth": cfg.get("auth", "clave" if cfg.get("requires_key") else ""),
                    "verified": cfg.get("verified", True),        # False = URL del proveedor sin probar en un equipo real
                    # Conectores que necesitan preparación fuera de Andromeda
                    # (Gmail, WhatsApp) y los de riesgo alto (WhatsApp no oficial).
                    "setup": cfg.get("setup", "auto"),
                    "risk": cfg.get("risk", "normal"),
                    "connected": conn.get("connected", False),
                    "tools": conn.get("tools", []),
                    "tool_count": conn.get("count", 0),
                    # Motivo del fallo, si lo hubo: sin esto el usuario solo ve
                    # "sin conectar" y no sabe qué hacer al respecto.
                    "error": (manager.last_error(sid) if manager else ""),
                    # CORE-03: deseado y real por separado
                    "desired": cfg.get("enabled", False),
                    **({"status": (st := manager.status_of(sid, cfg.get("enabled", False)))["status"],
                        "status_key": st["reason_key"]} if manager else
                       {"status": "desactivado" if not cfg.get("enabled") else "conectando", "status_key": ""}),
                })
        except Exception as exc:
            logger.error(f"Error leyendo mcp_servers.yaml: {exc}")

    return JSONResponse(content={"servers": servers, "count": len(servers)})


@router.put("/servers/{server_id}")
async def toggle_server(server_id: str, request: Request) -> JSONResponse:
    """
    Activa o desactiva un servidor MCP en el YAML.
    Body: {"enabled": true/false}
    """
    import yaml
    from pathlib import Path

    body = await request.json()
    # N3-028: `enabled` es un booleano JSON de verdad (bool("false") activaba el servidor); cualquier otra forma → 400 sin efectos.
    if not isinstance(body, dict) or not isinstance(body.get("enabled"), bool):
        return JSONResponse(status_code=400, content={"error": True, "message": "enabled debe ser true o false"})
    enabled = body["enabled"]

    if enabled and server_id.startswith("imp-"):               # importado de otra herramienta: solo con el comando exacto aprobado
        from app.mcp import imported as _imp
        s = _imp.load()["servers"].get(server_id)
        if s is None:
            return JSONResponse(status_code=404, content={"error": True, "message": f"Servidor '{server_id}' no existe"})
        if s.get("pin") == "unpinned":
            return JSONResponse(status_code=409, content={"error": True, "message": "Fija una versión exacta del paquete antes de activarlo (F48).",
                                                          "command": s["command"], "warnings": s.get("warnings", [])})
        if not s.get("approved"):
            return JSONResponse(status_code=409, content={"error": True, "needs_approval": True, "command": s["command"],
                                                          "fingerprint": s["fingerprint"], "warnings": s.get("warnings", []),
                                                          "message": "Aprueba primero el comando exacto."})

    settings = request.app.state.settings
    cfg_path = getattr(settings, 'mcp_servers_path', None) or "/config/mcp_servers.yaml"
    path = Path(cfg_path)
    if not path.exists():
        path = Path("config/mcp_servers.yaml")

    if not path.exists():
        return JSONResponse(status_code=404, content={
            "error": True, "message": "mcp_servers.yaml no encontrado"
        })

    try:
        with path.open("r", encoding="utf-8") as f:
            data = __import__('app.mcp.state', fromlist=['apply']).apply(yaml.safe_load(f) or {})
        if server_id not in (data.get("servers", {}) or {}):
            return JSONResponse(status_code=404, content={
                "error": True, "message": f"Servidor '{server_id}' no existe"
            })
        data["servers"][server_id]["enabled"] = enabled
        # Estado en la carpeta de datos del usuario, no en el YAML de la app
        # (en Windows está en Program Files y no se puede escribir).
        from app.mcp import state as _mcp_state
        _mcp_state.set_enabled(server_id, enabled)

        # Aplicar AL INSTANTE: al activar, conectamos ese servidor (npx/uvx lo
        # descarga solo la primera vez); al desactivar, lo desconectamos. Sin
        # necesidad de pulsar "Reconectar".
        manager = getattr(request.app.state, 'mcp_manager', None)
        result = {}
        install_note = ""
        if manager:
            if enabled:
                # Plug and play: si al servidor le falta su runtime (npx/uvx),
                # se intenta instalar antes de conectar en lugar de fallar y
                # dejar al usuario con instrucciones de terminal.
                from app.mcp import runtime_installer as ri
                ri.ensure_path_in_environ()
                srv_cfg = (data.get("servers", {}) or {}).get(server_id, {}) or {}
                runtime = ri.runtime_for_command(srv_cfg.get("command", []))
                if runtime and not ri.is_available(runtime):
                    # F47: NO se instala nada aquí. Se propone el comando literal
                    # y es el usuario quien lo confirma (POST /install-runtime).
                    logger.info(f"MCP [{server_id}]: falta '{runtime}'; se propone instalarlo")
                    outcome = await ri.install_runtime(runtime)
                    install_note = outcome["message"]
                    if not outcome["ok"]:
                        manager._set_status(server_id, {"needs_runtime": runtime})        # CORE-03: estado real
                        return JSONResponse(content={
                            "success": True, "server_id": server_id, "enabled": enabled, "desired": enabled,
                            "status": "requiere_runtime", "status_key": f"mcp.err.needs_{runtime}",
                            "connected": False, "tools": [], "tool_count": 0,
                            "needs_runtime": runtime, "manual_install": outcome["manual"],
                            "needs_confirmation": outcome.get("needs_confirmation", False),
                            "proposed_command": outcome.get("command"),
                            "message": outcome["message"],
                        })
                result = await manager.connect_one(server_id)
            else:
                from app.mcp import apps as _ap_rev
                _ap_rev.SESSIONS.revoke_server(server_id)                 # AME-018: sin servidor no hay interfaz
                result = await manager.disconnect_one(server_id)

        ok = result.get("connected", False)

        # CORE-03: un fallo NO borra la preferencia del usuario. Antes se revertía a «desactivado» y un fallo transitorio
        # (red, npx descargando) le hacía perder su elección; ahora queda «deseado» y se informa del estado REAL.
        # Clave traducible además del texto: la interfaz mostraba siempre
        # "Conectado — N herramientas." en español, fuera cual fuera el idioma.
        if enabled and not ok:
            message = result.get("error") or "No se pudo conectar."
            message_key = result.get("error_key") or (None if result.get("error") else "mcp.msg_failed")   # CORE-02: motivo traducible
        elif enabled:
            message = f"Conectado — {result.get('count', 0)} herramientas."
            message_key = "mcp.msg_connected"
        else:
            message = "Desactivado."
            message_key = "mcp.msg_disabled"
        if install_note and enabled:
            message = f"{install_note} {message}"

        estado = manager.status_of(server_id, enabled) if manager else {"status": "desactivado" if not enabled else "error",
                                                                          "reason_key": "mcp.st.error"}
        return JSONResponse(content={
            "success": True,
            "server_id": server_id,
            # CORE-03: `enabled` = lo que el usuario quiere (deseado); `connected`/`status` = lo que pasa de verdad.
            "enabled": enabled,
            "desired": enabled,
            "connected": ok,
            "status": estado["status"],
            "status_key": estado["reason_key"],
            "tools": result.get("tools", []),
            "tool_count": result.get("count", 0),
            "needs_key": result.get("needs_key", []),
            "needs_runtime": result.get("needs_runtime"),
            "message": message,
            "message_key": message_key,
            "message_args": {"count": result.get("count", 0)},
        })
    except Exception as exc:
        logger.exception(f"toggle {server_id}: {type(exc).__name__}")
        return JSONResponse(status_code=500, content={
            "error": True, "error_key": "mcp.err.toggle_failed", "message": "No se pudo cambiar el conector."
        })


@router.post("/servers/{server_id}/reconnect")
async def reconnect_server(server_id: str, request: Request) -> JSONResponse:
    """CORE-03: reconexión explícita desde la interfaz, con retroceso acotado (máx. 3 intentos) para fallos transitorios.
    Solo para servidores que el usuario quiere activos."""
    from app.mcp import state as _mcp_state
    manager = getattr(request.app.state, "mcp_manager", None)
    if manager is None:
        return JSONResponse(status_code=503, content={"error_key": "mcp.err.no_manager"})
    if not _mcp_state.overrides().get(server_id, False):
        return JSONResponse(status_code=409, content={"error_key": "mcp.st.disabled", "status": "desactivado"})
    from app.mcp import apps as _ap_rev
    _ap_rev.SESSIONS.revoke_server(server_id)                         # AME-018: otra conexión = otra sesión de interfaz
    res = await manager.reconnect_with_backoff(server_id)
    if res.get("not_found"):
        return JSONResponse(status_code=404, content={"error_key": "mcp.err.not_found"})
    est = manager.status_of(server_id, True)
    return JSONResponse(content={"server_id": server_id, "desired": True, "connected": bool(res.get("connected")),
                                 "status": est["status"], "status_key": est["reason_key"], "attempts": res.get("attempts"),
                                 "needs_key": res.get("needs_key", []), "needs_runtime": res.get("needs_runtime"),
                                 "tool_count": res.get("count", 0)})


# ── Claves de API de los servidores MCP ─────────────────────────────────────

@router.get("/keys")
async def list_keys() -> JSONResponse:
    """Nombres de las claves configuradas. Nunca devuelve sus valores."""
    from app.security import secrets_store
    return JSONResponse(content={"configured": secrets_store.list_configured()})


@router.get("/keys-protection")
async def keys_protection() -> JSONResponse:
    """Qué protege hoy a las claves (llavero o archivo) y por qué, en texto honesto para Ajustes (F46)."""
    from app.security import secrets_store
    return JSONResponse(content=secrets_store.protection())


@router.put("/keys/{key_name}")
async def set_key(key_name: str, request: Request) -> JSONResponse:
    """Guarda una clave de API y la aplica al proceso en curso.

    Se guarda en el directorio de datos del usuario con permisos 0600, de modo
    que no hace falta exportar variables de entorno antes de abrir la app.
    """
    from app.security import secrets_store
    body = await request.json()
    value = (body.get("value") or "").strip()
    if not value:
        return JSONResponse(status_code=400, content={"error_key": "err.value_empty"})
    try:
        secrets_store.set_key(key_name, value)
    except (ValueError, RuntimeError) as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})
    return JSONResponse(content={"saved": True, "key": key_name})


@router.delete("/keys/{key_name}")
async def delete_key(key_name: str) -> JSONResponse:
    """Elimina una clave guardada."""
    from app.security import secrets_store
    try:
        return JSONResponse(content={"deleted": secrets_store.delete_key(key_name)})
    except secrets_store.SecretDeletePending as exc:          # N3-015: llavero sin confirmar → no es «deleted»
        return JSONResponse(status_code=409, content={"deleted": False, "pending": True, "error": str(exc)})


@router.get("/diagnose")
async def diagnose(request: Request) -> JSONResponse:
    """Diagnóstico de por qué los servidores MCP no conectan.

    La mayoría de fallos tienen una de tres causas: falta el runtime (Node/uv),
    falta una clave de API, o el paquete concreto no se pudo descargar. Este
    endpoint las distingue para no dejar al usuario adivinando.
    """
    import shutil
    import os

    # CORE-01: el mismo PATH ampliado que el cliente MCP (app/core/paths.py)
    from app.platform_support import paths as _paths
    search_path = _paths.search_path()

    runtimes = {}
    for name, tool, install in (
        ("node", "npx", "https://nodejs.org  (o: brew install node)"),
        ("python-uv", "uvx", "https://docs.astral.sh/uv  (o: brew install uv)"),
    ):
        found = shutil.which(tool, path=search_path)
        runtimes[name] = {"tool": tool, "available": bool(found),
                          "path": found or "", "install_hint": install}

    manager = getattr(request.app.state, "mcp_manager", None)
    errors = {sid: manager.last_error(sid) for sid in getattr(manager, "_last_errors", {})} if manager else {}   # SEC-03: saneados
    connected = []
    if manager:
        summary = manager.get_tools_summary()
        connected = [sid for sid, s in (summary.get("servers", {}) or {}).items()
                     if s.get("connected")]

    return JSONResponse(content={
        "runtimes": runtimes,
        "connected_servers": connected,
        "errors": errors,
        "path_searched": search_path,
    })


@router.post("/install-runtime/{runtime}")
async def install_runtime(runtime: str, request: Request) -> JSONResponse:
    """Propone (y, con confirmación literal, ejecuta) la instalación de un runtime.

    F47: sin `{"command": "<comando propuesto>"}` en el cuerpo NO se ejecuta nada;
    la respuesta trae `proposed_command` para que la UI lo muestre tal cual.
    """
    from app.mcp import runtime_installer as ri
    if runtime not in ("uv", "node"):
        return JSONResponse(status_code=400,
                            content={"error": f"Runtime no soportado: {runtime}"})
    try:
        body = await request.json()
    except Exception:
        body = {}
    confirm = body.get("command") if isinstance(body, dict) else None
    outcome = await ri.install_runtime(runtime, confirm_command=confirm)
    return JSONResponse(content={
        "runtime": runtime,
        "installed": outcome["ok"],
        "needs_confirmation": outcome.get("needs_confirmation", False),
        "proposed_command": outcome.get("command"),
        "manual": outcome["manual"],
        "message": outcome["message"],
        "available_now": ri.is_available(runtime),
    })


# ── Importados de otras herramientas (C60) ─────────────────────────────────────

@router.get("/imported")
async def list_imported() -> JSONResponse:
    from app.mcp import imported
    return JSONResponse({"servers": [{"id": k, **v} for k, v in imported.load()["servers"].items()]})


@router.post("/imported")
async def add_imported(request: Request) -> JSONResponse:
    """Body: {"source": "claude|codex|gemini|cursor", "servers": {nombre: {command, args, env}}}. No activa ni ejecuta nada."""
    from app.mcp import imported
    body = await request.json()
    try:
        r = imported.add(str(body.get("source", "")), body.get("servers"))
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})
    return JSONResponse(r)


@router.post("/imported/{server_id}/approve")
async def approve_imported(server_id: str, request: Request) -> JSONResponse:
    """Body: {"fingerprint": "..."} — la huella del comando que se mostró al usuario."""
    from app.mcp import imported
    body = await request.json()
    if not imported.approve(server_id, str(body.get("fingerprint", ""))):
        return JSONResponse(status_code=409, content={"error": "huella incorrecta, servidor inexistente o versión sin fijar"})
    return JSONResponse({"approved": True})


@router.delete("/imported/{server_id}")
async def delete_imported(server_id: str, request: Request) -> JSONResponse:
    from app.mcp import imported
    manager = getattr(request.app.state, "mcp_manager", None)
    from app.mcp import apps as _ap_rev
    _ap_rev.SESSIONS.revoke_server(server_id)
    if manager:
        try:
            await manager.disconnect_one(server_id)
        except Exception:      # noqa: BLE001
            pass
    entrada = imported.load()["servers"].get(server_id)
    if entrada is None or not imported.remove(server_id):
        return JSONResponse(status_code=404, content={"error": "no existe"})
    # NEW-61: desinstalar elimina también sus huellas aprobadas, sus claves (las que ningún otro conector necesita) y su
    # perfil de aislamiento. La carpeta de trabajo propia del componente NO se borra (son datos; se dice cuál es).
    from app.execution import isolation_profiles
    from app.security import secrets_store
    from app.security.tool_fingerprint import FingerprintStore
    from app.platform_support import paths as _paths
    FingerprintStore(_paths.data_dir()).forget(f"global/{server_id}")
    if manager is not None and hasattr(manager, "blocked"):
        manager.blocked.pop(server_id, None)
    usadas = _keys_in_use(request, server_id)
    borradas, pendientes, conservadas = [], [], []
    for k in entrada.get("requires_key") or []:
        if "*" in usadas or k in usadas:
            conservadas.append(k); continue
        try:
            if secrets_store.delete_key(k):
                borradas.append(k)
        except secrets_store.SecretDeletePending:
            pendientes.append(k)
    try:
        isolation_profiles.assign("mcp", server_id, None)
    except isolation_profiles.ProfileError:
        pass
    carpeta = isolation_profiles.component_dir("mcp", server_id, create=False)
    return JSONResponse({"deleted": server_id, "fingerprints_forgotten": True, "keys_deleted": borradas,
                         "keys_pending_delete": pendientes, "keys_kept_shared": conservadas,
                         "component_dir_kept": str(carpeta) if carpeta.exists() else None})


# ── NEW-56: perfiles de aislamiento por componente ──────────────────────────────────────────────────────────────────────
@router.get("/isolation")
async def isolation_get() -> JSONResponse:
    from app.execution import sandbox
    from app.execution import isolation_profiles as iso
    from app.mcp import runtimes
    info = sandbox.detect()
    d = iso.describe()
    d["backend"] = {"os": info.kind, "container": runtimes.container_engine()}
    d["effective"] = {p: {"native": iso.effective(p, info.kind), "docker": iso.effective(p, "docker")} for p in iso.PROFILES}
    return JSONResponse(d)


@router.put("/isolation/{kind}/{name:path}")
async def isolation_put(kind: str, name: str, request: Request) -> JSONResponse:
    """Body: {"profile": "sin-red" | … | null, "domains": [...]} — persistente; se aplica al reconectar el servidor."""
    from app.execution import isolation_profiles as iso
    body = await request.json()
    try:
        a = iso.assign(kind, name, body.get("profile"), body.get("domains") or [])
    except iso.ProfileError as exc:
        return JSONResponse(status_code=422, content={"error": str(exc)})
    return JSONResponse({"kind": kind, "name": name, "assignment": a or None,
                         "note": "se aplica la próxima vez que arranque el componente"})


@router.get("/budget")
async def mcp_budget(request: Request, model: str = "", num_ctx: int = 0, params_b: float = 0.0, query: str = "") -> JSONResponse:
    """Medidor de herramientas (10.2-D): tokens estimados frente al presupuesto del modelo, y búsqueda local opcional (`query`)."""
    from app.mcp import tool_budget as tb
    manager = getattr(request.app.state, 'mcp_manager', None)
    tools = list(getattr(manager, "_all_tools", []) or []) if manager else []
    caps = None
    if model:
        try:
            from app.providers.inference_backend import OllamaBackend
            settings = getattr(request.app.state, "settings", None)
            base = _ollama_url(settings)
            caps = "tools" in await OllamaBackend(base, model).capabilities(model)
        except Exception:                                    # noqa: BLE001 — sin Ollama: la capacidad queda «desconocida», no «falsa»
            caps = None
    pb = params_b or tb.parse_params_b(model)
    out = tb.assess(tools, num_ctx=num_ctx or None, params_b=pb, has_tools_capability=caps)
    out["capability_known"] = caps is not None
    # H8 (Fase 13): coste por servidor (estimación) y aviso si algún servidor, solo, supera el presupuesto de tokens del modelo.
    per_server: dict[str, dict] = {}
    for t in tools:
        sid = getattr(t, "server_id", "") or "?"
        e = per_server.setdefault(sid, {"server": sid, "tools": []})
        e["tools"].append(t)
    out["per_server"] = sorted(
        ({"server": sid, "count": len(e["tools"]), "tokens": tb.measure(e["tools"])["tokens"],
          "over_budget": tb.measure(e["tools"])["tokens"] > out["budget_tokens"]} for sid, e in per_server.items()),
        key=lambda x: -x["tokens"])
    from app.mcp import mode as _mode
    out["tool_mode"] = _mode.configured_mode()
    if query:
        out["search"] = tb.ToolIndex(tools).search(query)
    return JSONResponse(content=out)


def _plataforma() -> str:
    import sys as _sys
    return _sys.platform


@router.get("/cli")
async def cli_profiles() -> JSONResponse:
    """Conectores de línea de comandos (config/cli_profiles): binario, si está instalado (buscando también en Homebrew,
    /usr/local… que una app abierta desde el Finder no ve), reglas, credenciales que puede leer y si el sandbox existe."""
    from app.execution import cli_runner
    from app.mcp.cli_policy import PROFILES_DIR, load_profile
    plataforma = _plataforma()
    out = []
    for f in sorted(PROFILES_DIR.glob("*.yaml")):
        p = load_profile(f.stem)
        if not p:
            continue
        ruta = cli_runner.which(p["binary"])
        out.append({"id": f.stem, "label": p.get("label") or f.stem, "binary": p["binary"],
                    "description": p.get("description") or "", "category": p.get("category") or "",
                    "installed": bool(ruta), "path": ruta or "", "readonly": not (p.get("ask") or p.get("write")),
                    "allow": len(p.get("allow") or []), "deny": len(p.get("deny") or []), "creds": p.get("creds") or [],
                    "network": p.get("network") is not False,
                    "docs": p.get("docs") or "", "install": p.get("install") or ""})
    k = cli_runner.kind()
    return JSONResponse({"profiles": out, "execution": "enabled" if k != "none" else "disabled", "sandbox": k,
                         "note": ("El agente ejecuta estas CLI dentro del sandbox ({}): sin shell, sin escribir fuera de una carpeta "
                                  "temporal y leyendo solo sus credenciales. Lo que no está en la lista de solo lectura te lo pregunta."
                                  ).format(k) if k != "none" else
                                 ("En Windows el CLI está deshabilitado: no hay una capa de aislamiento medida equivalente a "
                                  "Seatbelt o bubblewrap y no se finge (SEC-04)." if plataforma == "win32" else
                                  "Sin sandbox (Seatbelt en macOS o bubblewrap en Linux) el CLI no se ejecuta."),
                         "platform": plataforma})


@router.get("/cli/selftest")
async def cli_selftest() -> JSONResponse:
    """Prueba real del sandbox de CLI en esta máquina (arranca, no escribe en HOME, no lee ~/.ssh, escribe en su temporal)."""
    from app.execution import cli_runner
    return JSONResponse(await cli_runner.selftest())


@router.post("/cli/run")
async def cli_run(request: Request) -> JSONResponse:
    """Ejecuta UN comando de un perfil desde la interfaz (botón «Probar»). Mismo motor que el agente: DENY nunca; ASK solo
    con `approved: true`, que la interfaz envía tras enseñar el comando literal al usuario."""
    from app.execution import cli_runner
    body = await request.json()
    cmd = str(body.get("command") or "").strip()
    if not cmd or len(cmd) > 2000:
        return JSONResponse({"error_key": "err.invalid_request", "error": "empty or too long command"}, status_code=400)
    r = await cli_runner.run(cmd, approved=bool(body.get("approved")))
    code = {"deny": 403, "disabled": 503, "ask": 409, "error": 400}.get(r["status"], 200)
    return JSONResponse(r, status_code=code)


# ── Directorio de conectores (los 103 que declaran los plugins de Claude) · 07/11/2026 ─────────────────────────────────
@router.get("/directory")
async def mcp_directory() -> JSONResponse:
    from app.mcp import imported
    d = _claude_directory()
    have = set(imported.load()["servers"])
    out = []
    for c in d.get("connectors") or []:
        sid = imported.slug("claude", c["id"])
        out.append({**c, "added": sid in have, "auth": "oauth" if c.get("url") and not c.get("headers") else
                    ("key" if c.get("headers") else "local"), "verified": False})
    return JSONResponse({"connectors": out, "categories": d.get("categories") or {}})


@router.post("/directory/{connector_id}/add")
async def mcp_directory_add(connector_id: str) -> JSONResponse:
    """Lo añade a «importados»: DESACTIVADO y sin aprobar. Para activarlo hay que aprobar el comando exacto (huella)."""
    from app.mcp import imported
    c = next((x for x in _claude_directory().get("connectors") or [] if x["id"] == connector_id), None)
    if not c:
        return JSONResponse({"error_key": "err.not_found", "error": "not in the directory"}, status_code=404)
    cmd, names = directory_command(c)
    if not cmd or not cmd[0]:
        return JSONResponse({"error_key": "err.invalid_request", "error": "connector without command or URL"}, status_code=400)
    r = imported.add("claude", {connector_id: {"command": cmd, "env": {n: "" for n in names}}})
    return JSONResponse({"success": True, **r})


# ── NEW-61: catálogo de servidores MCP con revisión previa ────────────────────────────────────────────────────────────
def _cat_error(exc) -> JSONResponse:
    return JSONResponse(status_code=422, content={"error": str(exc)})


@router.get("/catalog/sources")
async def catalog_sources() -> JSONResponse:
    from app.control_plane import mcp_catalog as catalog
    return JSONResponse({"sources": catalog.list_sources()})


@router.post("/catalog/sources")
async def catalog_add_source(request: Request) -> JSONResponse:
    """Body: {"label", "kind": "file"|"url", "location"}. No descarga nada: para leerla, «actualizar»."""
    from app.control_plane import mcp_catalog as catalog
    b = await request.json()
    try:
        return JSONResponse(catalog.add_source(b.get("label", ""), b.get("kind", ""), b.get("location", "")))
    except catalog.CatalogError as exc:
        return _cat_error(exc)


@router.delete("/catalog/sources/{source_id}")
async def catalog_remove_source(source_id: str) -> JSONResponse:
    from app.control_plane import mcp_catalog as catalog
    try:
        ok = catalog.remove_source(source_id)
    except catalog.CatalogError as exc:
        return _cat_error(exc)
    return JSONResponse({"deleted": ok}, status_code=200 if ok else 404)


@router.post("/catalog/sources/{source_id}/refresh")
async def catalog_refresh(source_id: str) -> JSONResponse:
    """Única operación que lee la fuente (archivo o https con la política de red). Solo metadatos: no descarga servidores."""
    from app.control_plane import mcp_catalog as catalog
    try:
        return JSONResponse(await catalog.refresh(source_id))
    except catalog.CatalogError as exc:
        return _cat_error(exc)


@router.get("/catalog")
async def catalog_list(source: str = "", q: str = "") -> JSONResponse:
    """Entradas de las copias guardadas. Ver no descarga nada. Las descripciones son texto de terceros (no confiable)."""
    from app.control_plane import mcp_catalog as catalog
    es = catalog.entries(source or None)
    if q.strip():
        t = q.strip().lower()
        es = [e for e in es if t in e["id"] or t in e["name"].lower()]          # solo id y nombre: la descripción no puntúa
    return JSONResponse({"entries": es[:500], "total": len(es)})


@router.post("/catalog/review")
async def catalog_review(request: Request) -> JSONResponse:
    """Body: {"source", "id"} (id EXACTO). Devuelve la ficha, el token de revisión, el aislamiento recomendado y el diff."""
    from app.control_plane import mcp_catalog as catalog
    b = await request.json()
    try:
        return JSONResponse(catalog.review(str(b.get("source", "")), str(b.get("id", ""))))
    except catalog.CatalogError as exc:
        return JSONResponse(status_code=404, content={"error": str(exc)})


@router.post("/catalog/install")
async def catalog_install(request: Request) -> JSONResponse:
    """Body: {"source", "id", "review_token", "profile", "domains"?}. Instala DESACTIVADO con perfil de aislamiento."""
    from app.control_plane import mcp_catalog as catalog
    b = await request.json()
    try:
        return JSONResponse(catalog.install(str(b.get("source", "")), str(b.get("id", "")), str(b.get("review_token", "")),
                                            str(b.get("profile", "")), b.get("domains")))
    except catalog.CatalogError as exc:
        return JSONResponse(status_code=409, content={"error": str(exc)})


@router.get("/catalog/updates")
async def catalog_updates() -> JSONResponse:
    from app.control_plane import mcp_catalog as catalog
    return JSONResponse({"updates": catalog.updates()})


# ── NEW-03: tareas asíncronas MCP (mcp/tasks.py). Dueño = el de chat_jobs; la ajena responde 404. ──
def _task_owner(request: Request) -> str:
    from app.routes.chat_jobs import _owner
    return _owner(request)


def _task_err(e) -> JSONResponse:
    return JSONResponse(status_code=e.status, content={"error_key": e.key})


@router.get("/tasks")
async def mcp_tasks_list(request: Request) -> JSONResponse:
    manager = getattr(request.app.state, "mcp_manager", None)
    if not manager:
        return JSONResponse(content={"tasks": []})
    from app.mcp import tasks as _tk
    return JSONResponse(content={"tasks": _tk.store(manager).list(_task_owner(request))})


@router.post("/tasks")
async def mcp_tasks_start(request: Request) -> JSONResponse:
    """Inicia una herramienta como tarea remota, con la MISMA autorización que /call. Body: {server_id, tool, arguments}."""
    manager = getattr(request.app.state, "mcp_manager", None)
    if not manager:
        return JSONResponse(status_code=503, content={"error_key": "err.mcp_unavailable"})
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict) or not isinstance(body.get("tool"), str) or not isinstance(body.get("server_id"), str) \
            or not isinstance(body.get("arguments", {}), dict):
        return JSONResponse(status_code=400, content={"error_key": "err.tool_required"})
    args = body.get("arguments", {})
    sid, real, tool, denied = _authorize_user_call(manager, body["tool"], body["server_id"], args)
    if denied is not None:
        return denied
    from app.mcp import tasks as _tk
    ttl = body.get("ttl_ms") if isinstance(body.get("ttl_ms"), int) else None
    try:
        return JSONResponse(content={"task": await _tk.store(manager).start(_task_owner(request), sid, tool, args, ttl)})
    except _tk.TaskError as e:
        return _task_err(e)


async def _task_op(request: Request, tid: str, op: str) -> JSONResponse:
    manager = getattr(request.app.state, "mcp_manager", None)
    if not manager:
        return JSONResponse(status_code=503, content={"error_key": "err.mcp_unavailable"})
    from app.mcp import tasks as _tk
    st = _tk.store(manager)
    try:
        if op == "get":
            return JSONResponse(content={"task": st.get(_task_owner(request), tid)})
        if op == "result":
            return JSONResponse(content=await st.result(_task_owner(request), tid))
        return JSONResponse(content={"task": await getattr(st, op)(_task_owner(request), tid)})
    except _tk.TaskError as e:
        return _task_err(e)


@router.get("/tasks/{tid}")
async def mcp_task_get(tid: str, request: Request) -> JSONResponse:
    return await _task_op(request, tid, "get")


@router.post("/tasks/{tid}/refresh")
async def mcp_task_refresh(tid: str, request: Request) -> JSONResponse:
    return await _task_op(request, tid, "refresh")


@router.get("/tasks/{tid}/result")
async def mcp_task_result(tid: str, request: Request) -> JSONResponse:
    return await _task_op(request, tid, "result")


@router.post("/tasks/{tid}/cancel")
async def mcp_task_cancel(tid: str, request: Request) -> JSONResponse:
    """Solicita la cancelación. `cancel` queda «requested» hasta que el servidor informe `cancelled` («confirmed»)."""
    return await _task_op(request, tid, "cancel")


# ── NEW-05: interfaces de servidores MCP (mcp/apps.py) sobre la vista previa aislada (core/preview_csp). ──
def _app_err(e) -> JSONResponse:
    return JSONResponse(status_code=e.status, content={"error_key": e.key})


@router.get("/apps")
async def mcp_apps_list(request: Request) -> JSONResponse:
    manager = getattr(request.app.state, "mcp_manager", None)
    from app.mcp import apps as _ap
    return JSONResponse(content={"tools": _ap.app_tools(manager) if manager else []})


@router.post("/apps")
async def mcp_apps_open(request: Request) -> JSONResponse:
    """Abre la interfaz de una herramienta. Body: {server_id, tool, project_id}. Leer su recurso no ejecuta la herramienta."""
    manager = getattr(request.app.state, "mcp_manager", None)
    if not manager:
        return JSONResponse(status_code=503, content={"error_key": "err.mcp_unavailable"})
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict) or not isinstance(body.get("server_id"), str) or not isinstance(body.get("tool"), str):
        return JSONResponse(status_code=400, content={"error_key": "err.tool_required"})
    from app.mcp import apps as _ap
    try:
        s = await _ap.SESSIONS.open(manager, _task_owner(request), str(body.get("project_id") or ""), body["server_id"], body["tool"])
    except _ap.AppError as e:
        return _app_err(e)
    return JSONResponse(content={"session": {**s, "frame": f"/api/mcp/apps/{s['id']}/frame"}})


@router.get("/apps/{sid}/frame")
async def mcp_apps_frame(sid: str, request: Request):
    from fastapi.responses import HTMLResponse

    from app.core.preview_csp import mcp_app_csp
    from app.mcp import apps as _ap
    try:
        html = _ap.SESSIONS.html(sid, getattr(request.app.state, "mcp_manager", None))
    except _ap.AppError as e:
        return _app_err(e)
    return HTMLResponse(html, headers={"Content-Security-Policy": mcp_app_csp(), "Cache-Control": "no-store, max-age=0",
                                       "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"})


@router.post("/apps/{sid}/call")
async def mcp_apps_call(sid: str, request: Request) -> JSONResponse:
    """Acción pedida por la interfaz: vuelve al broker. Sesión+dueño+proyecto+servidor, esquema y la MISMA autorización que /call."""
    manager = getattr(request.app.state, "mcp_manager", None)
    if not manager:
        return JSONResponse(status_code=503, content={"error_key": "err.mcp_unavailable"})
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        return JSONResponse(status_code=400, content={"error_key": "err.mcp_app_args"})
    from app.mcp import apps as _ap
    try:
        s = _ap.SESSIONS.check_call(_task_owner(request), sid, str(body.get("project_id") or ""), body.get("server_id"),
                                    body.get("tool"), body.get("arguments", {}))
    except _ap.AppError as e:
        return _app_err(e)
    args = body.get("arguments", {})
    try:
        _ap.SESSIONS.ensure_live(manager, s)                     # AME-018: misma conexión, misma definición, no bloqueada
    except _ap.AppError as e:
        return _app_err(e)
    tool = manager.find_tool(s["server_id"], body["tool"])
    if tool is None:                                             # AME-017: la herramienta debe existir en el servidor de la sesión
        return JSONResponse(status_code=404, content={"error_key": "err.not_found"})
    if body["tool"] in (getattr(manager, "blocked", {}) or {}).get(s["server_id"], {}) or not _ap.validate_args(tool, args):
        return JSONResponse(status_code=400, content={"error_key": "err.mcp_app_args"})
    sid_, real, tool, denied = _authorize_user_call(manager, body["tool"], s["server_id"], args)
    if denied is not None:
        return denied
    result = await manager.call_tool(real, args, sid_)
    return JSONResponse(content={"text": result.text[:20000], "is_error": result.is_error,
                                 "error_msg": result.error_msg if result.is_error else None})


@router.delete("/apps/{sid}")
async def mcp_apps_close(sid: str, request: Request) -> JSONResponse:
    from app.mcp import apps as _ap
    try:
        _ap.SESSIONS.close(_task_owner(request), sid)
    except _ap.AppError as e:
        return _app_err(e)
    return JSONResponse(content={"closed": True})
