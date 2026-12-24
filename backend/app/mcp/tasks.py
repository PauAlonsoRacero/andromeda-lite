"""mcp/tasks.py — NEW-03: seguir tareas asíncronas de un servidor MCP (extensión «tasks»).

Esquema implementado: el de la revisión 2025-11-25 (experimental), escrito desde lo que se conoce de esa revisión y NO
releído en red en este lote (ver docs/adr/ y docs/dev/lote-P7b.md):
  · capacidad del servidor `tasks.requests.tools.call` (y `tasks.cancel` para cancelar); en 2026-07-28 la extensión
    `io.modelcontextprotocol/tasks` declarada en `capabilities.extensions` (forma NO verificada);
  · `tools/call` con `task: {ttl}` → `{task: {taskId, status, ttl, pollInterval, …}}`;
  · `tasks/get`, `tasks/result`, `tasks/cancel` con `{taskId}`; estados working|input_required|completed|failed|cancelled.
El soporte se deduce de las capacidades negociadas y de `execution.taskSupport` de la herramienta, nunca del nombre.

Garantías locales:
  · cada tarea tiene dueño (`owner`, el mismo de chat_jobs); otra cuenta la ve como inexistente;
  · cancelar SOLICITADO ≠ cancelación CONFIRMADA (solo cuenta la que el servidor informa con estado `cancelled`);
  · desconexión o reinicio = «sin contacto», nunca «fallida»; jamás se repite `tools/call` para recuperar algo;
  · el resultado se pide una vez y se guarda; volver a pedirlo no vuelve a tocar el servidor;
  · diario en disco (escritura atómica) para continuar tras reiniciar.
Lo que NO hace: entrada interactiva (`input_required`, ver ADR-008 / A44), `tasks/list`, notificaciones de estado.
"""
from __future__ import annotations

import time
import uuid
from pathlib import Path
from typing import Any, Callable

EXT_KEY = "io.modelcontextprotocol/tasks"
TERMINAL = ("completed", "failed", "cancelled")
REMOTE_STATES = ("working", "input_required") + TERMINAL
DEFAULT_TTL_MS = 3_600_000
MAX_TTL_MS = 24 * 3_600_000
MAX_TASKS = 200
MAX_RESULT_CHARS = 200_000
TASK_NOT_FOUND = -32602


def support(client) -> dict:
    """¿Admite el servidor tareas para `tools/call`? Mira solo lo NEGOCIADO. {supported, cancel, via}."""
    caps = getattr(client, "server_capabilities", None)
    if not isinstance(caps, dict):
        return {"supported": False, "cancel": False, "via": ""}
    t = caps.get("tasks")
    if isinstance(t, dict):
        req = t.get("requests") if isinstance(t.get("requests"), dict) else {}
        tools = req.get("tools") if isinstance(req.get("tools"), dict) else {}
        if isinstance(tools.get("call"), dict):
            return {"supported": True, "cancel": isinstance(t.get("cancel"), dict), "via": "capability"}
    ext = caps.get("extensions") if isinstance(caps.get("extensions"), dict) else {}
    if isinstance(ext.get(EXT_KEY), dict):                      # 2026-07-28: forma no verificada; se trata igual
        return {"supported": True, "cancel": True, "via": "extension"}
    return {"supported": False, "cancel": False, "via": ""}


def tool_mode(tool) -> str:
    """`execution.taskSupport` de la herramienta: forbidden (por defecto) | optional | required."""
    ex = getattr(tool, "execution", None) or {}
    v = ex.get("taskSupport") if isinstance(ex, dict) else None
    return v if v in ("optional", "required") else "forbidden"


class TaskError(Exception):
    def __init__(self, key: str, status: int = 400):
        super().__init__(key)
        self.key, self.status = key, status


def _now() -> float:
    return time.time()


class MCPTaskStore:
    """Tareas remotas conocidas. `clients(server_id)` devuelve el cliente conectado o None."""

    def __init__(self, path: Path | None, clients: Callable[[str], Any]):
        self.path = Path(path) if path else None
        self.clients = clients
        self._t: dict[str, dict] = {}
        self._load()

    # ── diario ──
    def _load(self) -> None:
        if not self.path:
            return
        try:
            import json
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for d in data.get("tasks", []) if isinstance(data, dict) else []:
            if isinstance(d, dict) and d.get("id") and d.get("remote_id") and d.get("owner"):
                d["reachable"] = False                          # tras reiniciar: sin contacto hasta refrescar
                self._t[d["id"]] = d

    def _save(self) -> None:
        if not self.path:
            return
        from app.platform_support.fsutil import atomic_write_json
        items = sorted(self._t.values(), key=lambda d: d.get("created", 0), reverse=True)[:MAX_TASKS]
        try:
            atomic_write_json(self.path, {"tasks": items})
        except OSError:
            pass                                                # el diario ayuda a continuar; nunca rompe la tarea

    # ── vista ──
    @staticmethod
    def view(d: dict) -> dict:
        out = {k: v for k, v in d.items() if k not in ("result", "owner", "args_digest")}
        out["has_result"] = d.get("result") is not None
        return out

    def _own(self, owner: str, tid: str) -> dict:
        d = self._t.get(tid)
        if d is None or d.get("owner") != owner:
            raise TaskError("err.not_found", 404)               # la ajena responde igual que la inexistente
        return d

    def list(self, owner: str) -> list[dict]:
        self._expire_all()
        return [self.view(d) for d in sorted(self._t.values(), key=lambda d: d.get("created", 0), reverse=True)
                if d.get("owner") == owner]

    def get(self, owner: str, tid: str) -> dict:
        d = self._own(owner, tid)
        self._expire(d)
        return self.view(d)

    def _expire(self, d: dict) -> None:
        ttl = d.get("ttl_ms")
        if d.get("status") not in TERMINAL and isinstance(ttl, (int, float)) and ttl > 0 \
                and _now() > d.get("created", 0) + ttl / 1000.0 and not d.get("expired"):
            d["expired"] = True                                 # pasó el plazo del servidor: puede que ya no la conserve

    def _expire_all(self) -> None:
        for d in self._t.values():
            self._expire(d)

    def _apply(self, d: dict, task: dict) -> None:
        st = task.get("status")
        if st in REMOTE_STATES:
            d["status"] = st
        if isinstance(task.get("statusMessage"), str):
            d["message"] = task["statusMessage"][:300]
        if isinstance(task.get("pollInterval"), (int, float)):
            d["poll_ms"] = max(500, min(int(task["pollInterval"]), 600_000))
        if isinstance(task.get("ttl"), (int, float)) and task["ttl"] > 0:
            d["ttl_ms"] = min(int(task["ttl"]), MAX_TTL_MS)
        if d.get("cancel") == "requested":
            if d["status"] == "cancelled":
                d["cancel"] = "confirmed"
            elif d["status"] in ("completed", "failed"):
                d["cancel"] = "too_late"                        # terminó antes: el efecto pudo producirse
        d["updated"] = _now()

    def _client(self, d: dict):
        c = self.clients(d["server_id"])
        ok = c is not None and getattr(c, "connected", False)
        d["reachable"] = bool(ok)
        return c if ok else None

    # ── operaciones ──
    async def start(self, owner: str, server_id: str, tool, arguments: dict, ttl_ms: int | None = None) -> dict:
        """Inicia `tools/call` como tarea. El llamador YA autorizó la llamada exacta (misma política que /api/mcp/call)."""
        c = self.clients(server_id)
        if c is None or not getattr(c, "connected", False):
            raise TaskError("err.mcp_unavailable", 503)
        if not support(c)["supported"] or tool_mode(tool) == "forbidden":
            raise TaskError("err.mcp_tasks_unsupported", 409)  # sin soporte: se dice, no se finge asincronía
        ttl = int(min(max(ttl_ms or DEFAULT_TTL_MS, 1), MAX_TTL_MS))
        from app.platform_support import timeouts as _to
        resp = await c.request("tools/call", {"name": tool.name, "arguments": arguments, "task": {"ttl": ttl}},
                               timeout=_to.get("MCP_CALL_S"))
        if not isinstance(resp, dict):
            raise TaskError("err.mcp_task_failed", 502)
        import hashlib
        import json
        d = {"id": uuid.uuid4().hex[:12], "owner": owner, "server_id": server_id, "tool": tool.name,
             "args_digest": hashlib.sha256(json.dumps(arguments, sort_keys=True, default=str).encode()).hexdigest()[:16],
             "created": _now(), "updated": _now(), "status": "working", "cancel": "none", "reachable": True,
             "expired": False, "ttl_ms": ttl, "poll_ms": 5000, "message": "", "result": None}
        task = resp.get("task")
        if isinstance(task, dict) and isinstance(task.get("taskId"), str) and task["taskId"]:
            d["remote_id"] = task["taskId"][:200]
            self._apply(d, task)
        else:                                                   # el servidor contestó en el acto: se registra tal cual
            d["remote_id"] = "sync:" + d["id"]
            d["status"] = "failed" if resp.get("isError") is True else "completed"
            d["result"] = self._clip(resp)
        self._t[d["id"]] = d
        if len(self._t) > MAX_TASKS:
            for old in sorted(self._t.values(), key=lambda x: x.get("created", 0))[:len(self._t) - MAX_TASKS]:
                self._t.pop(old["id"], None)
        self._save()
        return self.view(d)

    async def refresh(self, owner: str, tid: str) -> dict:
        d = self._own(owner, tid)
        self._expire(d)
        if d["status"] in TERMINAL or d["remote_id"].startswith("sync:"):
            return self.view(d)
        c = self._client(d)
        if c is None:                                           # sin contacto ≠ fallida
            self._save()
            return self.view(d)
        from app.platform_support import timeouts as _to
        r = await c.request("tasks/get", {"taskId": d["remote_id"]}, timeout=_to.get("MCP_LIST_S"))
        if isinstance(r, dict):
            self._apply(d, r.get("task") if isinstance(r.get("task"), dict) else r)
        elif (getattr(c, "last_rpc_error", None) or {}).get("code") == TASK_NOT_FOUND:
            d["status_unknown"] = True                          # el servidor ya no la conoce (caducó o reinició)
        self._save()
        return self.view(d)

    async def result(self, owner: str, tid: str) -> dict:
        d = self._own(owner, tid)
        if d.get("result") is not None:                         # una sola vez: nunca se repite la petición ni la tarea
            return {"task": self.view(d), "result": d["result"]}
        if d["status"] not in ("completed", "failed"):
            raise TaskError("err.mcp_task_not_ready", 409)
        c = self._client(d)
        if c is None:
            raise TaskError("err.mcp_unavailable", 503)
        from app.platform_support import timeouts as _to
        r = await c.request("tasks/result", {"taskId": d["remote_id"]}, timeout=_to.get("MCP_CALL_S"))
        if not isinstance(r, dict):
            raise TaskError("err.mcp_task_failed", 502)
        d["result"] = self._clip(r)
        self._save()
        return {"task": self.view(d), "result": d["result"]}

    async def cancel(self, owner: str, tid: str) -> dict:
        d = self._own(owner, tid)
        if d["status"] in TERMINAL:
            raise TaskError("err.mcp_task_finished", 409)
        c = self._client(d)
        if c is None:
            raise TaskError("err.mcp_unavailable", 503)        # sin contacto no se marca nada como cancelado
        if not support(c)["cancel"]:
            raise TaskError("err.mcp_tasks_unsupported", 409)
        from app.platform_support import timeouts as _to
        r = await c.request("tasks/cancel", {"taskId": d["remote_id"]}, timeout=_to.get("MCP_LIST_S"))
        if not isinstance(r, dict):
            raise TaskError("err.mcp_task_failed", 502)        # sin respuesta o rechazo: ni solicitada ni confirmada
        d["cancel"] = "requested"                               # el servidor la recibió; confirmada solo con estado `cancelled`
        self._apply(d, r.get("task") if isinstance(r.get("task"), dict) else r)
        self._save()
        return self.view(d)

    @staticmethod
    def _clip(r: dict) -> dict:
        content = r.get("content") if isinstance(r.get("content"), list) else []
        text = "\n".join(str(b.get("text", "")) for b in content if isinstance(b, dict) and b.get("type") == "text")
        return {"text": text[:MAX_RESULT_CHARS], "is_error": r.get("isError") is True,
                "truncated": len(text) > MAX_RESULT_CHARS}


_STORE: MCPTaskStore | None = None


def store(manager) -> MCPTaskStore:
    """Almacén único del proceso, con diario en el directorio de datos."""
    global _STORE
    if _STORE is None or getattr(_STORE, "_manager", None) is not manager:
        from app.platform_support import paths as _paths
        _STORE = MCPTaskStore(_paths.data_dir() / "mcp_tasks.json",
                              lambda sid: getattr(manager, "_clients", {}).get(sid))
        _STORE._manager = manager
    return _STORE
