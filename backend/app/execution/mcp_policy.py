"""Clasificación y contexto de aprobación de herramientas MCP resueltas."""
from __future__ import annotations

from app.mcp.trust import server_trusted as server_trusted


# Herramientas que solo LEEN, por la primera palabra de su nombre (read_file, list_files, getIssue, search_repositories…).
# Es una heurística de nombre: los servidores MCP no declaran de forma fiable si una herramienta escribe, así que
# lo desconocido se trata como «con efectos» (fail-closed).
_LECTURA = {"read", "get", "list", "search", "find", "fetch", "describe", "query", "view", "show", "stat", "lookup", "ls"}


def es_solo_lectura(nombre: str) -> bool:
    import re
    sin_servidor = re.split(r"[./:]", str(nombre or ""))[-1]
    palabras = re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", sin_servidor)
    return bool(palabras) and palabras[0].lower() in _LECTURA


def approval_context(server_id: str | None, tool) -> dict:
    """POST-HAR-01 / POST-MCP-01: contexto que entra en el digest de la aprobación de una llamada MCP. Incluye la HUELLA de la
    definición (nombre+descripción+esquema) con que se pidió: si el servidor se reconecta con otra definición, la aprobación
    pendiente deja de coincidir (otro digest) y la ruta de aprobar la rechaza. Sin definición no hay huella (= no coincide nunca)."""
    ctx = {"server": server_id or ""}
    from app.browser import handoff as _ho
    if _ho.is_browser_server(server_id):                   # NEW-15: tras una cesión con cambios, lo aprobado antes deja de valer
        ctx["handoff"] = _ho.HANDOFF.approval_tag()
        from app.browser.delegated import delegated as _dlg
        ctx.update(_dlg().approval_context())              # NEW-38: sesión delegada → la aprobación va atada al sitio y página reales
    if tool is not None:
        from app.security.tool_fingerprint import fingerprint
        ctx["fp"] = fingerprint(getattr(tool, "name", ""), getattr(tool, "description", "") or "", getattr(tool, "input_schema", None))
    return ctx



def _hint_vale(manager, tool) -> bool:
    """AND-98: `readOnlyHint` del servidor solo se registra. Con la tabla propia activa, «solo lectura» exige entrada vigente
    `read` (huella igual); sin tabla (interruptor ANDROMEDA_MCP_CLASS_TABLE=0) vale la confianza del conector como antes."""
    from app.security import permissions as _perm
    if not server_trusted(manager, getattr(tool, "server_id", "")):
        return False
    if not _perm.mcp_table_enabled():
        return True
    e = _perm.mcp_class_lookup(tool)
    return e is not None and e.get("class") == "read"


def herramienta_solo_lectura(manager, nombre: str) -> bool:
    """¿Puede ejecutarse tras leer contenido externo? (Fase 1.5) El NOMBRE ya no basta para un servidor de terceros:
       · integradas de Andromeda → la regla por nombre (son nuestras);
       · de terceros → solo si el servidor DECLARA `readOnlyHint: true` (y no `destructiveHint`) o el usuario la listó en
         `read_only_tools` de su configuración. Sin declaración = con efectos (falla cerrado). Un `get_…` que escribe ya no se cuela.
       · si no se encuentra la herramienta → la regla por nombre (la llamada fallará de todos modos)."""
    tool = next((t for t in (getattr(manager, "tools", None) or []) if t.name == nombre), None)
    if tool is None:
        return es_solo_lectura(nombre)
    if getattr(tool, "server_id", "builtin-fs") == "builtin-fs":
        return es_solo_lectura(nombre)
    ann = getattr(tool, "annotations", None) or {}
    if ann.get("destructiveHint") is True or ann.get("readOnlyHint") is False:
        return False
    if ann.get("readOnlyHint") is True:
        return _hint_vale(manager, tool)   # P36 + AND-98: la declaración de un conector solo vale si es de confianza Y la tabla propia lo confirma
    try:
        declaradas = ((manager._load_config().get("servers") or {}).get(tool.server_id) or {}).get("read_only_tools") or []
    except Exception:                                                      # noqa: BLE001
        declaradas = []
    return nombre in declaradas



def riesgo_exacto(manager, sid: str, real: str, tool, args: dict | None):
    """N3-003: (riesgo, anotaciones) de una herramienta ya RESUELTA (servidor + nombre real), con el mismo criterio que el chat:
    «solo lectura» solo si es nativa por nombre, o de terceros con la declaración vigente en un servidor de confianza o listada por el
    usuario. Un homónimo externo `read_file` no es lectura por su nombre."""
    from app.security import permissions as _perm
    nativa = sid == "builtin-fs"
    confia = nativa or server_trusted(manager, sid)
    ann = _perm.annotations_for(tool, confia)
    if nativa:
        declarada = es_solo_lectura(real)
    else:
        a = getattr(tool, "annotations", None) or {}
        if a.get("destructiveHint") is True or a.get("readOnlyHint") is False:
            declarada = False
        elif a.get("readOnlyHint") is True:
            declarada = confia and _hint_vale(manager, tool)
        else:
            try:
                declarada = real in (((manager._load_config().get("servers") or {}).get(sid) or {}).get("read_only_tools") or [])
            except Exception:                                  # noqa: BLE001
                declarada = False
    if declarada:
        return "read", _perm.ToolAnnotations(read_only=True, destructive=False, idempotent=True, open_world=ann.open_world)
    if nativa and real == "delete_file":
        return "modify", ann                                   # a la papelera: reversible
    return _perm.classify(real, args or {}), ann
