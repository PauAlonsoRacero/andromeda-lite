"""mcp/apps.py — NEW-05: interfaces interactivas de servidores MCP («MCP Apps»), como ADAPTADOR sobre la vista previa.

Esquema seguido (extensión MCP Apps, `io.modelcontextprotocol/ui`; NO releído en red en este lote):
  · la herramienta declara `_meta.ui.resourceUri` con esquema `ui://`;
  · el recurso se lee con `resources/read` del MISMO servidor; tipo `text/html;profile=mcp-app` (se acepta `text/html`);
  · la interfaz habla con el anfitrión por `postMessage` en JSON-RPC; las acciones (`tools/call`) vuelven al backend.

Aislamiento (no se crea otro renderizador; se reutiliza core/preview_csp):
  · el HTML se sirve con CSP `sandbox allow-scripts` SIN `allow-same-origin` (origen opaco: no lee cookies, almacenamiento
    ni el DOM de Andromeda), `connect-src 'none'` y sin subrecursos salvo `data:` (red desactivada; no hay permiso de red
    en esta versión);
  · ninguna clave ni puente nativo llega al JavaScript: el iframe solo puede enviar mensajes que el panel valida (origen,
    emisor, sesión, esquema) y reenvía a `/api/mcp/apps/{id}/call`, que aplica la MISMA autorización que `/api/mcp/call`;
  · cada sesión está atada a dueño, proyecto, servidor y herramientas de ese servidor; cerrar la sesión la borra.
"""
from __future__ import annotations

import secrets
import time

MIME_OK = ("text/html;profile=mcp-app", "text/html")
MAX_HTML = 512 * 1024
MAX_SESSIONS = 20
SESSION_TTL_S = 3600
MAX_ARGS_CHARS = 64 * 1024


class AppError(Exception):
    def __init__(self, key: str, status: int = 400):
        super().__init__(key)
        self.key, self.status = key, status


def ui_uri(tool) -> str:
    """`_meta.ui.resourceUri` si es `ui://…`; cualquier otro esquema (https, file…) se ignora."""
    meta = getattr(tool, "meta", None) or {}
    ui = meta.get("ui") if isinstance(meta.get("ui"), dict) else {}
    uri = ui.get("resourceUri") if isinstance(ui.get("resourceUri"), str) else meta.get("ui/resourceUri")
    return uri if isinstance(uri, str) and uri.startswith("ui://") and len(uri) <= 500 else ""


def app_tools(manager) -> list[dict]:
    """Herramientas de servidores conectados que declaran interfaz."""
    out = []
    for sid, c in sorted((getattr(manager, "_clients", {}) or {}).items()):
        if not getattr(c, "connected", False):
            continue
        for t in getattr(c, "tools", []) or []:
            if ui_uri(t):
                out.append({"server_id": sid, "tool": t.name, "uri": ui_uri(t), "description": (t.description or "")[:200]})
    return out


class AppSessions:
    def __init__(self):
        self._s: dict[str, dict] = {}

    def _gc(self) -> None:
        now = time.time()
        for k in [k for k, v in self._s.items() if now - v["created"] > SESSION_TTL_S]:
            self._s.pop(k, None)

    def _own(self, owner: str, sid: str) -> dict:
        self._gc()
        s = self._s.get(sid)
        if s is None or s["owner"] != owner:
            raise AppError("err.not_found", 404)
        return s

    async def open(self, manager, owner: str, project: str, server_id: str, tool_name: str) -> dict:
        c = (getattr(manager, "_clients", {}) or {}).get(server_id)
        if c is None or not getattr(c, "connected", False):
            raise AppError("err.mcp_unavailable", 503)
        tool = manager.find_tool(server_id, tool_name)
        uri = ui_uri(tool) if tool is not None else ""
        if not uri:
            raise AppError("err.not_found", 404)
        from app.platform_support import timeouts as _to
        r = await c.request("resources/read", {"uri": uri}, timeout=_to.get("MCP_LIST_S"))
        contents = r.get("contents") if isinstance(r, dict) and isinstance(r.get("contents"), list) else []
        item = next((x for x in contents if isinstance(x, dict) and x.get("uri") == uri), None)
        if item is None or str(item.get("mimeType", "")).replace(" ", "").lower() not in MIME_OK \
                or not isinstance(item.get("text"), str) or len(item["text"].encode("utf-8", "replace")) > MAX_HTML:
            raise AppError("err.mcp_app_invalid", 422)      # otro recurso, binario, tipo no HTML o demasiado grande
        self._gc()
        if len(self._s) >= MAX_SESSIONS:
            oldest = min(self._s.values(), key=lambda v: v["created"])
            self._s.pop(oldest["id"], None)
        sid = secrets.token_urlsafe(18)
        self._s[sid] = {"id": sid, "owner": owner, "project": project or "", "server_id": server_id, "tool": tool_name,
                        "uri": uri, "html": item["text"], "created": time.time(), "calls": 0,
                        "_client": c, "_fp": _tool_fp(tool)}            # AME-018: atada a ESTA conexión y a ESTA definición
        return {"id": sid, "server_id": server_id, "tool": tool_name, "uri": uri}

    def html(self, sid: str, manager=None) -> str:
        """El iframe no lleva cookies útiles (origen opaco): el identificador aleatorio de la sesión es la capacidad."""
        self._gc()
        s = self._s.get(sid)
        if s is None:
            raise AppError("err.mcp_app_gone", 404)
        if manager is not None:
            self.ensure_live(manager, s)
        return s["html"]

    # ── AME-018: revocación ──────────────────────────────────────────────────────────────────────────────────────
    def revoke_server(self, server_id: str) -> int:
        """Cierra todas las sesiones de un servidor (se desconecta, se cambia o se reconecta). Devuelve cuántas."""
        ids = [k for k, v in self._s.items() if v["server_id"] == server_id]
        for k in ids:
            self._s.pop(k, None)
        return len(ids)

    def ensure_live(self, manager, s: dict) -> None:
        """La sesión sigue valiendo solo si el servidor es la MISMA conexión, está vivo y la herramienta que dio la interfaz no
        cambió (huella) ni está bloqueada. Si no, se revoca (se borra) y falla con 410."""
        sid = s["server_id"]
        c = (getattr(manager, "_clients", {}) or {}).get(sid)
        tool = manager.find_tool(sid, s["tool"]) if c is not None and getattr(c, "connected", False) else None
        blocked = s["tool"] in (getattr(manager, "blocked", {}) or {}).get(sid, {})
        if c is None or c is not s.get("_client") or tool is None or blocked or _tool_fp(tool) != s.get("_fp"):
            self._s.pop(s["id"], None)
            raise AppError("err.mcp_app_gone", 410)

    def check_call(self, owner: str, sid: str, project: str, server_id: str, tool: str, arguments) -> dict:
        """Una acción pedida por la interfaz: misma sesión, mismo proyecto, mismo servidor, argumentos objeto acotado."""
        s = self._own(owner, sid)
        if (project or "") != s["project"]:
            raise AppError("err.mcp_app_scope", 403)               # otro proyecto
        if server_id != s["server_id"] or not isinstance(tool, str) or not tool:
            raise AppError("err.mcp_app_scope", 403)               # otro servidor
        if not isinstance(arguments, dict):
            raise AppError("err.mcp_app_args", 400)
        import json
        if len(json.dumps(arguments, default=str)) > MAX_ARGS_CHARS:
            raise AppError("err.mcp_app_args", 413)
        s["calls"] += 1
        return s

    def close(self, owner: str, sid: str) -> bool:
        self._own(owner, sid)
        return self._s.pop(sid, None) is not None

    def count(self) -> int:
        return len(self._s)


def _tool_fp(tool) -> str:
    try:
        from app.security.tool_fingerprint import FingerprintStore
        return FingerprintStore.entry_fp(tool)
    except Exception:                                      # noqa: BLE001 — sin huella: se compara el esquema entero
        import json
        return json.dumps([getattr(tool, "name", ""), getattr(tool, "description", ""), getattr(tool, "input_schema", None)],
                          sort_keys=True, default=str)


def arg_problems(tool, arguments) -> list[str]:
    """AME-017: incumplimientos de `arguments` contra el `inputSchema` con el validador común de MCP (`mcp/structured.validate`:
    type, enum, const, required, additionalProperties, anidados, allOf/anyOf/oneOf, límites; bool ≠ integer). Sin valores."""
    if not isinstance(arguments, dict):
        return ["$: los argumentos deben ser un objeto"]
    sch = getattr(tool, "input_schema", None)
    if not isinstance(sch, dict) or not sch:
        return []
    from app.mcp.structured import validate
    return validate(arguments, sch)


def validate_args(tool, arguments: dict) -> bool:
    """True si los argumentos cumplen el esquema de la herramienta. Un servidor sigue validando lo suyo."""
    return not arg_problems(tool, arguments)


SESSIONS = AppSessions()
