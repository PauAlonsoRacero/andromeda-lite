"""mcp_project.py — servidores MCP por carpeta de trabajo, para el agente en modo Code (1.4 §7).

· La configuración se guarda en la carpeta de datos (`code_mcp/<id>.json`) y SOLO la cambia el usuario desde la API/interfaz.
  Nunca se lee de ficheros del repositorio (`.mcp.json`…): abrir un repositorio ajeno no puede arrancar programas.
· Un servidor solo se conecta si el trabajo lo pide (`project_mcp: true`), y se cierra al terminar el trabajo.
· Las herramientas llegan al agente como `mcp__<servidor>__<herramienta>`: son contenido externo (marcan el turno como contaminado),
  no son de solo lectura (piden permiso en cada llamada) salvo las que el usuario declare en `read_only_tools`, y no existen en modo Plan.
· El proceso del servidor corre con los permisos del usuario y entorno mínimo (como los conectores globales): sin aislamiento de SO.
"""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

from app.execution.tools import Tool, ToolContext, ToolError, ToolRegistry

MAX_SERVERS = 8
MAX_TOOLS_PER_SERVER = 40
CALL_TIMEOUT_S = 60.0
_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,29}$")
_ENV = re.compile(r"^[A-Z_][A-Z0-9_]{0,63}$")


def skill_net_blocks_mcp(ctx, server: str, cfg: dict) -> str | None:
    """NEW-41 (gancho MCP): con una skill que limita la red activa, un servidor MCP solo se usa si su perfil de aislamiento
    (NEW-56) no tiene red, o si todos sus dominios permitidos están entre los destinos declarados por la skill.
    Andromeda no ve a qué destino conecta el servidor por dentro, así que sin perfil (o con red libre) se deniega."""
    net = (getattr(ctx, "extra", None) or {}).get("skill_net")
    if net is None:
        return None
    from app.execution import isolation_profiles as iso
    from app.skills import policy as skpol
    a = iso.get("mcp", server, cfg)
    perfil = iso.PROFILES.get((a or {}).get("profile") or "", {})
    if perfil.get("network") == "none":
        return None
    if perfil.get("network") == "allowlist" and all(skpol.host_allowed(d, "GET", net["scope"]) for d in a.get("domains") or ["-"]):
        return None
    quien = f" «{net.get('label')}»" if net.get("label") else ""
    return (f"hay una skill activa{quien} que limita la red y el servidor MCP «{server}» puede conectar a destinos no "
            "declarados por ella: asígnale el perfil «sin-red» o «red-limitada» con esos dominios, o quita la skill del turno")

class McpConfigError(ValueError):
    pass


def validate(cfg) -> dict:
    """Devuelve la configuración normalizada o lanza McpConfigError."""
    if not isinstance(cfg, dict) or not isinstance(cfg.get("servers"), dict):
        raise McpConfigError("se espera {\"servers\": {nombre: {...}}}")
    out = {}
    if len(cfg["servers"]) > MAX_SERVERS:
        raise McpConfigError(f"máximo {MAX_SERVERS} servidores")
    for name, s in cfg["servers"].items():
        if not _NAME.match(str(name)):
            raise McpConfigError(f"nombre de servidor no válido «{name}» (minúsculas, números, - y _; máx. 30)")
        if not isinstance(s, dict):
            raise McpConfigError(f"{name}: debe ser un objeto")
        cmd = s.get("command")
        if not isinstance(cmd, list) or not 1 <= len(cmd) <= 20 or not all(isinstance(x, str) and 0 < len(x) <= 300 and "\0" not in x for x in cmd):
            raise McpConfigError(f"{name}: `command` debe ser una lista de 1–20 textos (programa y argumentos, sin shell)")
        env = s.get("env") or {}
        if not isinstance(env, dict) or len(env) > 20 or not all(_ENV.match(str(k)) and isinstance(v, str) and len(v) <= 500 for k, v in env.items()):
            raise McpConfigError(f"{name}: `env` debe ser {{NOMBRE: texto}} (máx. 20)")
        ro = s.get("read_only_tools") or []
        if not isinstance(ro, list) or len(ro) > 50 or not all(isinstance(x, str) and 0 < len(x) <= 100 for x in ro):
            raise McpConfigError(f"{name}: `read_only_tools` debe ser una lista de nombres")
        out[str(name)] = {"command": cmd, "env": env, "read_only_tools": ro, "enabled": bool(s.get("enabled", True))}
    return {"servers": out}


class ProjectMcpStore:
    def __init__(self, data_dir: Path):
        self.dir = Path(data_dir) / "code_mcp"

    def _path(self, fid: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{12}", fid or ""):
            raise McpConfigError("id de carpeta no válido")
        return self.dir / f"{fid}.json"

    def get(self, fid: str) -> dict:
        try:
            return validate(json.loads(self._path(fid).read_text(encoding="utf-8")))
        except (OSError, ValueError, McpConfigError):
            return {"servers": {}}

    def put(self, fid: str, cfg) -> dict:
        norm = validate(cfg)
        self.dir.mkdir(parents=True, exist_ok=True)
        p = self._path(fid)
        from app.platform_support.fsutil import atomic_write_text as _awt  # CORE-04
        _awt(p, json.dumps(norm, ensure_ascii=False, indent=2))
        return norm

    def delete(self, fid: str) -> bool:
        p = self._path(fid)
        if p.exists():
            p.unlink()
            return True
        return False


def _result_text(res) -> str:
    if res.is_error:
        raise ToolError(res.error_msg or "el servidor MCP devolvió un error")
    return res.text or "(sin texto)"


class ProjectMcp:
    """Conexiones vivas de UN trabajo. Úsese con `async with` o llamando a `close()` al terminar."""

    def __init__(self, cfg: dict, client_factory=None, fingerprints=None, scope: str = ""):
        self.cfg = cfg
        self.fingerprints, self.scope = fingerprints, scope          # huella TOFU de las herramientas (Fase 1.5)
        self.blocked: dict[str, dict] = {}                              # servidor → {herramienta: {kind, diff}}
        self.clients: dict[str, object] = {}
        self.status: dict[str, dict] = {}
        if client_factory is None:
            from app.mcp.protocol import MCPStdioClient
            client_factory = MCPStdioClient
        self._factory = client_factory

    async def connect(self) -> dict:
        for name, s in self.cfg.get("servers", {}).items():
            if not s.get("enabled", True):
                self.status[name] = {"connected": False, "tools": 0, "error": "desactivado"}
                continue
            client = self._factory(server_id=f"project:{name}", command=list(s["command"]), env=dict(s.get("env") or {}))
            try:
                ok = await asyncio.wait_for(client.connect(), timeout=30)
            except Exception as exc:                       # noqa: BLE001
                ok, client.last_error = False, f"{type(exc).__name__}: {exc}"
            if ok:
                self.clients[name] = client
                bloq = {}
                if self.fingerprints is not None:
                    bloq = self.fingerprints.check(f"{self.scope}/{name}", client.tools[:MAX_TOOLS_PER_SERVER])["blocked"]
                    self.blocked[name] = bloq
                self.status[name] = {"connected": True, "tools": len(client.tools[:MAX_TOOLS_PER_SERVER]) - len(bloq), "error": "",
                                     "blocked": sorted(bloq)}
            else:
                self.status[name] = {"connected": False, "tools": 0, "error": (getattr(client, "last_error", "") or "no se pudo conectar")[:200]}
        return self.status

    def register(self, reg: ToolRegistry, loop: asyncio.AbstractEventLoop) -> list[str]:
        """Añade las herramientas al registro del agente. `loop` es el bucle donde viven los clientes."""
        added = []
        for name, client in self.clients.items():
            declared_ro = set(self.cfg["servers"][name].get("read_only_tools") or [])
            for t in client.tools[:MAX_TOOLS_PER_SERVER]:
                if t.name in self.blocked.get(name, {}):
                    continue                                              # nueva o cambiada sin reaprobar: el modelo no la ve
                full = f"mcp__{name}__{re.sub(r'[^A-Za-z0-9_-]', '_', t.name)}"[:64]
                schema = t.input_schema if isinstance(t.input_schema, dict) and t.input_schema.get("type") == "object" else {"type": "object", "properties": {}}

                def handler(ctx: ToolContext, args: dict, _c=client, _n=t.name, _srv=name) -> str:
                    if (why := skill_net_blocks_mcp(ctx, _srv, self.cfg["servers"].get(_srv) or {})):
                        raise ToolError(why)
                    from app.browser.policy import navigation_problem      # SA2-03: navegador del agente en Code
                    if (why := navigation_problem(_n, args)):
                        raise ToolError(f"navegación bloqueada: {why}")
                    fut = asyncio.run_coroutine_threadsafe(_c.call_tool(_n, args), loop)
                    try:
                        return _result_text(fut.result(timeout=CALL_TIMEOUT_S))
                    except TimeoutError as exc:
                        fut.cancel()
                        raise ToolError(f"el servidor MCP tardó más de {CALL_TIMEOUT_S:.0f}s") from exc
                reg.register(Tool(full, f"[MCP {name}] {t.description or t.name}"[:600], schema, handler,
                                  read_only=t.name in declared_ro, category="mcp", external=True))
                added.append(full)
        return added

    async def close(self) -> None:
        for c in self.clients.values():
            try:
                await c.disconnect()
            except Exception:                              # noqa: BLE001
                pass
        self.clients.clear()
