"""
manager.py — Gestor central de servidores MCP de Andromeda.

Gestiona múltiples servidores MCP simultáneamente.
Lee la configuración de config/mcp_servers.yaml.
Expone todas las herramientas unificadas al orquestador.

Servidores incluidos por defecto:
  filesystem  — leer/escribir/listar archivos locales
  shell       — ejecutar comandos en la terminal
  github      — interactuar con repositorios GitHub
  browser     — control básico del navegador (via playwright)
  database    — consultas a SQLite/PostgreSQL
"""

from app.platform_support import paths as _paths
import asyncio
import time
import logging
import os
from pathlib import Path

import yaml

from app.mcp.protocol import MCPStdioClient, MCPTool, MCPResult, sort_tools

logger = logging.getLogger("andromeda.mcp.manager")

try:
    from app.observability import diagnostics as diag
except Exception:                                        # pragma: no cover
    class _Nulo:                                         # el registro nunca es obligatorio
        @staticmethod
        def log(*a, **k): pass
        @staticmethod
        def is_enabled(): return False
    diag = _Nulo()



class MCPManager:
    """
    Gestor central de todos los servidores MCP.
    Se inicializa al arrancar Andromeda y mantiene los clientes conectados.
    """

    def __init__(self, config_path: str = "config/mcp_servers.yaml"):
        self._clients:  dict[str, MCPStdioClient] = {}
        # server_id → motivo del último fallo de conexión, para diagnóstico en la UI
        self._last_errors: dict[str, str] = {}
        # CORE-03: estado REAL por servidor, separado del DESEADO (que vive en mcp/state.py y no se toca al fallar)
        self._status: dict[str, dict] = {}
        self._config_path = config_path
        self._all_tools:  list[MCPTool] = []
        self._initialized = False
        self._gen: dict[str, int] = {}            # N3-011: generación por servidor; desactivar/soltar la incrementa y caduca lo en vuelo
        self._attempt_gen: dict[str, int] = {}
        self._inflight: dict[str, tuple[int, asyncio.Task]] = {}   # N3-011: un solo intento de conexión por servidor y generación
        self.blocked: dict[str, dict] = {}        # servidor → {herramienta: {kind, diff}}: nuevas o cambiadas sin reaprobar (Fase 1.5)
        self._fp = None

    def fingerprints(self):
        if self._fp is None:
            from pathlib import Path

            from app.security.tool_fingerprint import FingerprintStore
            self._fp = FingerprintStore(_paths.data_dir())
        return self._fp

    async def initialize(self) -> None:
        """Conecta todos los servidores MCP habilitados en la configuración."""
        config = self._load_config()
        servers = config.get("servers", {})

        tasks = []
        for server_id, server_cfg in servers.items():
            if not server_cfg.get("enabled", False):
                logger.debug(f"MCP [{server_id}] deshabilitado — skip")
                continue
            tasks.append(self.connect_one(server_id))       # CORE-03: mismas comprobaciones y estado que al activar

        if tasks:
            results = await asyncio.gather(*tasks, return_exceptions=True)
            connected = sum(1 for r in results if isinstance(r, dict) and r.get("connected"))
            diag.log("mcp", f"inicialización: {connected}/{len(tasks)} conectados",
                     data={"errores": [str(r)[:90] for r in results
                                       if isinstance(r, Exception)]},
                     level="success" if connected == len(tasks) else "warn")
            logger.info(f"MCP Manager: {connected}/{len(tasks)} servidores conectados")

        # Consolidar todas las herramientas (nativas siempre: el chat crea archivos de fábrica) por la pasarela P37
        self._rebuild_tools()

        self._initialized = True
        logger.info(f"MCP Manager listo: {len(self._all_tools)} herramientas disponibles")

    def _rebuild_tools(self) -> None:
        """Recalcula la lista consolidada por la pasarela (P37): nombres sin eclipse, descripciones saneadas, sin lo bloqueado."""
        from app.mcp.gateway import expose
        crudas = []
        for sid, client in self._clients.items():
            if not self._alive(client):                        # N3-012: un cliente muerto no ofrece herramientas
                continue
            crudas.extend(t for t in client.tools if t.name not in self.blocked.get(sid, {}))      # lo bloqueado no se ofrece
        try:
            from app.execution.mcp_builtins import builtin_tools
            crudas.extend(builtin_tools())
        except Exception as exc:                               # noqa: BLE001
            logger.warning(f"No se pudieron cargar herramientas nativas: {exc}")
        expuestas, self._names = expose(crudas)
        self._all_tools = sort_tools(expuestas)                # F49: orden estable entre arranques

    @staticmethod
    def _alive(client) -> bool:
        """N3-012: contrato único = la propiedad `connected` del cliente (detecta al proceso muerto). Un doble sin ella cuenta como vivo."""
        return bool(getattr(client, "connected", True))

    def reviews(self):
        if getattr(self, "_rv", None) is None:
            from app.mcp.gateway import ReviewStore
            self._rv = ReviewStore(_paths.data_dir())
        return self._rv

    def audit(self):
        if getattr(self, "_audit", None) is None:
            from app.mcp.gateway import AuditLog
            self._audit = AuditLog(_paths.data_dir())
        return self._audit

    def _review_block(self, server_id: str, client) -> None:
        """S36: descripción sospechosa o desmedida → en revisión (no se ofrece) hasta que el usuario la acepte."""
        from app.mcp.gateway import review_reasons
        for t in client.tools:
            motivos = review_reasons(t)
            if motivos and t.name not in self.blocked.get(server_id, {}) and not self.reviews().accepted(server_id, t):
                self.blocked.setdefault(server_id, {})[t.name] = {"kind": "revisar", "motivos": motivos,
                                                                  "diff": "# descripción original\n" + (t.description or "")[:2000]}

    def _lint_schemas(self, server_id: str, client) -> None:
        """AND-89: aviso (no bloquea) de calidad de esquemas/descripciones del servidor, antes de exponer sus herramientas."""
        from app.mcp.schema_lint import lint_report
        lint_report(self, server_id, client, logger)

    def approve_change(self, server_id: str, tool_name: str, fp: str | None = None) -> bool:
        """V2-MCP-01: reaprobación por compare-and-set. Exige que la definición VIVA (la que se ofrecería al modelo) tenga la huella
        pendiente y, si el llamador la envía, que sea la que se mostró al usuario. Cualquier discrepancia o error → False y sigue bloqueada."""
        client = self._clients.get(server_id)
        live = next((t for t in (client.tools if client else []) if t.name == tool_name), None)
        if live is None or not self._alive(client):
            return False
        from app.security.tool_fingerprint import FingerprintStore
        try:
            ok = self.fingerprints().approve(f"global/{server_id}", tool_name, expected_fp=fp, current_fp=FingerprintStore.entry_fp(live))
        except Exception:                                      # noqa: BLE001 — un fallo nunca abre confianza
            logger.warning(f"MCP [{server_id}]: no se pudo aprobar «{tool_name}»", exc_info=True)
            return False
        if ok:
            self.blocked.get(server_id, {}).pop(tool_name, None)
            self._rebuild_tools()
        return ok

    def accept_review(self, server_id: str, tool_name: str) -> bool:
        client = self._clients.get(server_id)
        info = self.blocked.get(server_id, {}).get(tool_name)
        t = next((x for x in (client.tools if client else []) if x.name == tool_name), None)
        if not info or info.get("kind") != "revisar" or t is None:
            return False
        self.reviews().accept(server_id, t)
        self.blocked[server_id].pop(tool_name, None)
        self._rebuild_tools()
        return True

    # ── CORE-03: estado real ────────────────────────────────────────────────
    STATUSES = ("desactivado", "conectando", "conectado", "requiere_clave", "requiere_runtime", "error")

    def _set_status(self, server_id: str, res: dict) -> None:
        if res.get("connected"):
            st, key = "conectado", "mcp.st.connected"
        elif res.get("needs_key"):
            st, key = "requiere_clave", "mcp.st.needs_key"
        elif res.get("needs_runtime"):
            st, key = "requiere_runtime", f"mcp.err.needs_{res['needs_runtime']}"
        else:
            st, key = "error", res.get("error_key") or "mcp.st.error"
        self._status[server_id] = {"status": st, "reason_key": key, "at": time.time(),
                                   "needs_key": res.get("needs_key") or [], "needs_runtime": res.get("needs_runtime")}

    def status_of(self, server_id: str, desired: bool) -> dict:
        """Estado mostrado: lo deseado manda sobre «desactivado»; lo real sobre lo demás. Nunca inventa «conectado»."""
        if not desired:
            return {"status": "desactivado", "reason_key": "mcp.st.disabled"}
        if server_id in self._clients and self._alive(self._clients[server_id]):          # N3-012: `connected`, no `is_connected`
            return {"status": "conectado", "reason_key": "mcp.st.connected"}
        st = self._status.get(server_id)
        if server_id in self._clients and (st is None or st.get("status") == "conectado"):
            # N3-012: el cliente sigue en el dict pero su proceso murió: nunca se informa «conectado» con un estado viejo
            return {"status": "error", "reason_key": "mcp.st.error", "needs_key": [], "needs_runtime": None}
        if st is None:
            return {"status": "conectando", "reason_key": "mcp.st.connecting"}
        return {k: st[k] for k in ("status", "reason_key", "needs_key", "needs_runtime")}

    async def reconnect_with_backoff(self, server_id: str, *, attempts: int = 3, base_s: float = 2.0,
                                     sleep=asyncio.sleep) -> dict:
        """Reintento con retroceso exponencial (2 s, 4 s…) SOLO para fallos transitorios: si falta una clave o un
        runtime, reintentar no sirve y se devuelve al momento. Acotado: nunca reintenta para siempre."""
        res: dict = {}
        for i in range(max(1, attempts)):
            res = await self.connect_one(server_id)
            if res.get("connected") or res.get("needs_key") or res.get("needs_runtime") or res.get("not_found"):
                break
            if i < attempts - 1:
                await sleep(base_s * (2 ** i))
        res["attempts"] = i + 1
        return res

    async def connect_one(self, server_id: str) -> dict:
        """Conecta (o reconecta) un servidor y anota su estado real (CORE-03).

        N3-011: un solo intento por servidor y generación (dos conexiones concurrentes comparten dueño y resultado) y fencing:
        si mientras se conecta se desactiva o se suelta el servidor (`disconnect_one`/`disconnect_all`), el resultado caduca,
        el cliente nuevo se cierra y NO se reinserta en `_clients`."""
        while True:
            cur = self._inflight.get(server_id)
            gen = self._gen.get(server_id, 0)
            if cur is None or cur[1].done():
                break
            if cur[0] == gen:
                return await asyncio.shield(cur[1])
            try:                                               # intento de una generación caducada: esperar a que termine y empezar otro
                await asyncio.shield(cur[1])
            except Exception:                                  # noqa: BLE001
                pass
        task = asyncio.ensure_future(self._connect_fenced(server_id, gen))
        self._inflight[server_id] = (gen, task)
        try:
            return await task
        finally:
            if (self._inflight.get(server_id) or (None, None))[1] is task:
                self._inflight.pop(server_id, None)

    async def _connect_fenced(self, server_id: str, gen: int) -> dict:
        self._attempt_gen[server_id] = gen
        self._status[server_id] = {"status": "conectando", "reason_key": "mcp.st.connecting", "at": time.time(),
                                   "needs_key": [], "needs_runtime": None}
        res = await self._connect_one(server_id)
        if self._gen.get(server_id, 0) != gen:                 # caducado: ni estado ni herramientas de un intento viejo
            return {"connected": False, "stale": True, "tools": [], "count": 0, "error_key": "mcp.err.connect_failed",
                    "error": "La conexión se canceló porque el servidor se desactivó mientras conectaba."}
        self._set_status(server_id, res)
        return res

    def _stale(self, server_id: str) -> bool:
        return self._gen.get(server_id, 0) != self._attempt_gen.get(server_id, self._gen.get(server_id, 0))

    async def _connect_one(self, server_id: str) -> dict:
        """Conecta (o reconecta) un único servidor por id, leyendo su config
        fresca del YAML. Devuelve {connected, tools, count, error?, needs_key?}."""
        import os as _os
        config = self._load_config()
        cfg = (config.get("servers", {}) or {}).get(server_id)
        if cfg is None:
            return {"connected": False, "not_found": True, "error_key": "mcp.err.not_found",
                    "error": f"Servidor '{server_id}' no existe"}

        # ¿Faltan claves de entorno requeridas? Mensaje claro y accionable.
        # SEC-03 (G-002): la misma resolución que al conectar (entorno o almacén). Antes aquí solo se miraba el entorno y
        # una clave guardada desde la interfaz devolvía «necesita configurar» para siempre.
        from app.security import secrets_store as _secrets
        required = cfg.get("requires_key", []) or []
        missing = [k for k in required if not _secrets.resolve_secret(k)]
        if missing:
            return {
                "connected": False,
                "tools": [], "count": 0,
                "needs_key": missing,
                "error": (f"Este servidor necesita configurar: {', '.join(missing)}. "
                          f"Añádela en Configuración › MCP Tools › {server_id} y vuelve a activar."),
            }

        # CORE-02 (G-001): comprobar la dependencia ANTES de lanzar nada, con un motivo que la interfaz pueda traducir
        from app.mcp import runtimes as _rt, runtime_installer as _ri
        _needs = _rt.needs_of(cfg)
        if _needs and _rt.isolation_of(cfg) == "native":
            _ri.ensure_path_in_environ()
            if not _ri.is_available(_needs):
                nombre = "Node.js (npx)" if _needs == "node" else "uv (uvx)"
                msg = f"Falta {nombre}. Instálalo desde Conectores (se te mostrará el comando antes de ejecutarlo) y vuelve a activar."
                self._last_errors[server_id] = msg
                return {"connected": False, "tools": [], "count": 0, "needs_runtime": _needs,
                        "error_key": f"mcp.err.needs_{_needs}", "error": msg}

        # Si ya estaba conectado, lo cerramos antes para reconectar limpio
        old = self._clients.pop(server_id, None)
        if old is not None:
            try:
                await old.disconnect()
            except Exception:
                pass
        if self._stale(server_id):                             # N3-011: se desactivó mientras se cerraba el anterior
            return {"connected": False, "stale": True, "tools": [], "count": 0}
        try:
            ok = await self._connect_server(server_id, cfg)
        except FileNotFoundError:
            self._rebuild_tools()
            _n = _needs or "node"
            tool = "Node.js (npx)" if _n == "node" else "uv (uvx)"
            return {"connected": False, "tools": [], "count": 0, "needs_runtime": _n, "error_key": f"mcp.err.needs_{_n}",
                    "error": f"Falta {tool} en el sistema. Instálalo para usar este servidor."}
        except Exception as exc:
            self._rebuild_tools()
            # CORE-03: el detalle técnico va saneado al registro y a «last_error» (panel de detalle); la respuesta lleva
            # un motivo traducible, nunca `str(exc)` en bruto.
            from app.security.log_redaction import sanitize
            self._last_errors[server_id] = sanitize(f"{type(exc).__name__}: {exc}")[:400]
            logger.warning(f"MCP [{server_id}] no conectó: {self._last_errors[server_id]}")
            return {"connected": False, "error_key": "mcp.err.connect_failed",
                    "error": "No se pudo conectar. Mira el detalle del conector."}
        self._rebuild_tools()
        client = self._clients.get(server_id)
        return {
            "connected": bool(ok),
            "tools": [t.name for t in client.tools] if client else [],
            "count": len(client.tools) if client else 0,
            "error": None if ok else "No se pudo conectar. Revisa que el runtime esté instalado.",
            **({} if ok else {"error_key": "mcp.err.connect_failed"}),
        }

    async def disconnect_one(self, server_id: str) -> dict:
        """Desconecta y olvida un único servidor por id."""
        self._gen[server_id] = self._gen.get(server_id, 0) + 1   # N3-011: caduca cualquier conexión en vuelo
        self._status.pop(server_id, None)
        client = self._clients.pop(server_id, None)
        if client is not None:
            try:
                await client.disconnect()
            except Exception:
                pass
        self._rebuild_tools()
        return {"connected": False, "server_id": server_id}


    async def disconnect_all(self) -> int:
        """Cierra todos los servidores MCP. Devuelve cuántos se cerraron.

        Cada servidor es un proceso hijo (npx/uvx). Si la aplicación termina sin
        cerrarlos, quedan huérfanos consumiendo memoria hasta que el usuario los
        mata a mano o reinicia.
        """
        for sid in set(self._clients) | set(self._inflight):
            self._gen[sid] = self._gen.get(sid, 0) + 1         # N3-011
        clients = list(self._clients.items())
        self._clients.clear()
        cerrados = 0
        for server_id, client in clients:
            try:
                await client.disconnect()
                cerrados += 1
            except Exception as exc:                       # noqa: BLE001
                logger.warning(f"MCP [{server_id}] no se cerró limpiamente: {exc}")
        self._rebuild_tools()
        return cerrados
    async def _connect_server(self, server_id: str, cfg: dict) -> bool:
        raw_command = cfg.get("command", [])
        env         = cfg.get("env", {})
        # Expandir variables de entorno tanto en los argumentos del comando
        # como en el env del servidor (p.ej. ${ANDROMEDA_WORKSPACE}, ${BRAVE_API_KEY})
        # F45: las claves se resuelven AQUÍ, por conector (entorno o almacén),
        # y solo llegan al proceso de quien las declara.
        from app.security import secrets_store
        import re as _re

        secretos = set(cfg.get("requires_key", []) or [])

        def _expand(text: str, *, argv: bool = False) -> str:
            def _sub(m):
                name = m.group(1) or m.group(2)
                if argv and name in secretos:
                    # SEC-03 (G-003): un secreto NUNCA se escribe en la línea de comandos (se ve con `ps` y acaba en registros).
                    # Se deja la referencia literal: el valor viaja en el entorno del hijo, que es quien la resuelve
                    # (mcp-remote sustituye ${VAR} en --header a partir de su entorno).
                    return m.group(0)
                return secrets_store.resolve_secret(name) or os.environ.get(name, "")
            return _re.sub(r"\$\{(\w+)\}|\$(\w+)", _sub, str(text))

        command = [_expand(part, argv=True) for part in raw_command]
        from app.browser import handoff as _ho
        if _ho.is_browser_server(server_id):                 # NEW-38: sesión delegada → perfil dedicado del sitio (nunca el personal)
            from app.browser.delegated import delegated as _dlg
            command += _dlg().launch_args()
        # Una variable declarada pero sin valor no se pasa vacía: pisaría el valor por defecto del propio conector.
        expanded_env = {k: v for k, v in ((k, _expand(v)) for k, v in env.items()) if v != ""}
        for key in secretos:
            value = secrets_store.resolve_secret(key)
            if value:
                expanded_env.setdefault(key, value)

        # Avisar si faltan claves requeridas (no abortamos: algunos toleran su ausencia)
        missing = [k for k in secretos if not secrets_store.resolve_secret(k)]
        if missing:
            logger.warning(
                f"MCP [{server_id}] requiere variable(s) de entorno sin definir: {missing}. "
                f"El servidor puede fallar al conectar."
            )

        # P31/P38: runtimes opcionales (docker/wsl) solo si el conector los pide
        cleanup: list[list[str]] = []
        from app.mcp import runtimes
        # NEW-56: perfil de aislamiento asignado (persistente). Si no se puede garantizar, el servidor NO arranca.
        from app.execution import isolation_profiles as _iso
        plan = None
        try:
            plan = _iso.plan_mcp(server_id, cfg, command, expanded_env)
        except (_iso.ProfileError, runtimes.RuntimeError_) as exc:
            self._last_errors[server_id] = f"Aislamiento: {exc}"
            logger.warning(f"MCP [{server_id}]: no arranca, {exc}")
            return False
        if plan is not None:
            client = MCPStdioClient(server_id=server_id, command=plan["argv"], env=expanded_env)
            client.isolated_env = plan["env"]
            client.cwd = plan["cwd"]
            client.cleanup_argv = plan["cleanup"]
            client.isolation = plan["effective"]
            return await self._finish_connect(server_id, client, missing)
        if runtimes.isolation_of(cfg) != "native":
            try:
                command, cleanup = runtimes.wrap(cfg, server_id, command, workspace=os.environ.get("ANDROMEDA_WORKSPACE"),
                                                 env_keys=sorted(expanded_env))
            except runtimes.RuntimeError_ as exc:
                self._last_errors[server_id] = str(exc)
                logger.warning(f"MCP [{server_id}]: {exc}")
                return False
        client = MCPStdioClient(server_id=server_id, command=command, env=expanded_env)
        client.cleanup_argv = cleanup
        return await self._finish_connect(server_id, client, missing)

    async def _finish_connect(self, server_id: str, client, missing: list) -> bool:
        ok = await client.connect()
        if ok and self._stale(server_id):
            # N3-011: el usuario desactivó/soltó el servidor durante el handshake: se cierra el cliente y NO se reinserta
            try:
                await client.disconnect()
            except Exception:                                  # noqa: BLE001
                pass
            return False
        if ok:
            self._clients[server_id] = client
            self._last_errors.pop(server_id, None)
            try:
                self.blocked[server_id] = self.fingerprints().check(f"global/{server_id}", client.tools)["blocked"]
            except Exception:                                  # noqa: BLE001 — N3-001: sin verificación NO se ofrece nada (falla cerrado)
                logger.warning(f"MCP [{server_id}]: no se pudo comprobar la huella de sus herramientas; quedan retiradas")
                self.blocked[server_id] = {t.name: {"kind": "verification_failed",
                                                    "diff": "No se pudo verificar esta herramienta contra lo que aprobaste; "
                                                            "no se ofrece ni se ejecuta hasta poder comprobarla."}
                                           for t in client.tools}
            self._review_block(server_id, client)
            self._lint_schemas(server_id, client)
            if self.blocked[server_id]:
                logger.warning(f"MCP [{server_id}]: herramientas bloqueadas hasta reaprobar: {sorted(self.blocked[server_id])}")
            logger.info(f"MCP [{server_id}] conectado — {len(client.tools)} herramientas")
        else:
            # Conservar el motivo real para mostrarlo en la UI. Si faltan claves,
            # ese es el diagnóstico más útil y va primero.
            reason = client.last_error or "No se pudo conectar."
            if missing:
                reason = f"Falta configurar: {', '.join(missing)}"
            self._last_errors[server_id] = reason
            logger.warning(f"MCP [{server_id}] no disponible: {reason}")
        return ok

    def stderr_tail(self, server_id: str, limit: int = 1500) -> str:
        """S29: final del stderr del servidor (saneado: sin claves ni rutas personales), para Diagnóstico."""
        client = self._clients.get(server_id)
        if client is None or not hasattr(client, "stderr_text"):
            return ""
        from app.security.log_redaction import sanitize
        return sanitize(client.stderr_text()[-limit:])

    def last_error(self, server_id: str) -> str:
        """Motivo del último fallo de conexión de un servidor (cadena vacía si ninguno). Saneado (SEC-03 paso 3)."""
        from app.security.log_redaction import sanitize
        return sanitize(self._last_errors.get(server_id, ""))

    def find_tool(self, server_id: str | None, real_name: str):
        """Definición exacta de (servidor, herramienta real) o None: la identidad sobre la que se autoriza (N3-003)."""
        if server_id == "builtin-fs":
            try:
                from app.execution.mcp_builtins import builtin_tools
                return next((t for t in builtin_tools() if t.name == real_name), None)
            except Exception:                                  # noqa: BLE001
                return None
        client = self._clients.get(server_id or "")
        if client is not None and not self._alive(client):     # N3-012: cliente muerto → sin herramientas
            return None
        return next((t for t in (client.tools if client else []) if t.name == real_name), None)

    def resolve(self, tool_name: str, server_id: str | None = None) -> tuple[str | None, str]:
        """P37: nombre expuesto (o `<servidor>__<herramienta>`) → (servidor, nombre real). Sin búsqueda por nombre suelto."""
        if server_id is not None:
            return server_id, tool_name
        return getattr(self, "_names", {}).get(tool_name, (None, tool_name))

    async def call_tool(self, tool_name: str, arguments: dict, server_id: str | None = None,
                         timeout_s: float | None = None) -> MCPResult:
        """
        Llama a una herramienta MCP con timeout (CORE-08: `MCP_CALL_S` del mapa de core/timeouts + 5 s de margen, para
        que el plazo del protocolo salte antes y avise al servidor con notifications/cancelled). Todo pasa por la pasarela: resolución del nombre
        expuesto, bloqueo de lo no aprobado y auditoría con hash encadenado (P37.6).
        """
        import time as _t
        if timeout_s is None:
            from app.platform_support import timeouts as _to
            timeout_s = _to.get("MCP_CALL_S") + 5.0
        sid, real = self.resolve(tool_name, server_id)
        t0 = _t.monotonic()
        try:
            res = await asyncio.wait_for(self._call_tool_impl(real, arguments, sid), timeout=timeout_s)
        except asyncio.TimeoutError:
            logger.warning(f"MCP herramienta '{tool_name}' superó {timeout_s}s — cancelada")
            res = MCPResult(
                tool_name=real, server_id=sid or "unknown",
                content=[], is_error=True,
                error_msg=f"La herramienta '{tool_name}' tardó más de {timeout_s:.0f}s y se canceló.",
            )
        try:
            self.audit().record(sid or "desconocido", real, arguments, (_t.monotonic() - t0) * 1000, not res.is_error,
                                len((res.text or "").encode("utf-8", "replace")))
        except Exception:                                      # noqa: BLE001 — auditar nunca rompe la llamada
            logger.warning("MCP: no se pudo escribir la auditoría", exc_info=True)
        return res

    async def _call_tool_impl(self, tool_name: str, arguments: dict, server_id: str | None = None) -> MCPResult:

        # Herramientas nativas de Andromeda (sin proceso externo)
        if server_id == "builtin-fs":
            from app.execution.mcp_builtins import call_builtin
            return await call_builtin(tool_name, arguments)

        if tool_name in self.blocked.get(server_id or "", {}):
            return MCPResult(tool_name=tool_name, server_id=server_id, content=[], is_error=True,
                             error_msg=f"La herramienta '{tool_name}' cambió desde que la aprobaste y está bloqueada hasta que la reapruebes.")

        if server_id is None or server_id not in self._clients:
            return MCPResult(
                tool_name=tool_name, server_id=server_id or "unknown",
                content=[], is_error=True,
                error_msg=f"Herramienta '{tool_name}' no encontrada en ningún servidor MCP"
            )

        return await self._clients[server_id].call_tool(tool_name, arguments)

    # ── Prompts MCP (prompts/list y prompts/get): solo borradores, nunca se envían solos ──
    def server_trusted(self, server_id: str) -> bool:
        from app.mcp.trust import server_trusted

        return server_trusted(self, server_id)

    def prompts_catalog(self) -> list[dict]:
        """Lo ya listado (caché de cada cliente conectado), sin red. [{server, trusted, prompts:[…]}]."""
        return [{"server": sid, "trusted": self.server_trusted(sid), "prompts": list(c.prompts)}
                for sid, c in sorted(self._clients.items()) if c.connected and c.prompts]

    async def list_prompts(self, refresh: bool = False) -> list[dict]:
        """Como `prompts_catalog`, pero pide `prompts/list` a los servidores que no se han consultado (o a todos con `refresh`)."""
        for c in list(self._clients.values()):
            if c.connected:
                try:
                    await c.list_prompts(force=refresh)
                except Exception:                              # noqa: BLE001 — un servidor roto no esconde a los demás
                    logger.warning(f"MCP [{c.server_id}]: prompts/list falló", exc_info=True)
        return self.prompts_catalog()

    async def get_prompt(self, server_id: str, name: str, arguments: dict | None, *, acknowledged: bool = False) -> dict:
        """`prompts/get` → borrador saneado (`prompts.compose_draft`). Exige servidor conectado, prompt listado y, si el servidor no
        es de confianza, confirmación explícita. Los argumentos se validan contra lo que el prompt declara. Queda en la auditoría."""
        import time as _t

        from app.mcp import prompts as _pr
        client = self._clients.get(server_id)
        if client is None or not client.connected:
            raise _pr.PromptUnavailable("servidor MCP no conectado")
        await client.list_prompts()
        spec = next((p for p in client.prompts if p["name"] == name), None)
        if spec is None:
            raise _pr.PromptUnavailable("prompt inexistente en ese servidor")
        trusted = self.server_trusted(server_id)
        if not trusted and not acknowledged:
            raise _pr.NeedsConfirm("servidor no verificado: confirma para leer su prompt")
        args = _pr.validate_arguments(spec, arguments)
        t0 = _t.monotonic()
        raw = await client.get_prompt(name, args)
        draft, ok = None, False
        try:
            if raw is None:
                raise _pr.PromptUnavailable("el servidor no respondió a prompts/get")
            draft = _pr.compose_draft(raw, server_id=server_id, trusted=trusted)
            ok = True
            return draft
        finally:
            try:
                self.audit().record(server_id, f"prompts/get:{name}", args, (_t.monotonic() - t0) * 1000, ok,
                                    len((draft or {}).get("text", "").encode("utf-8", "replace")))
            except Exception:                                  # noqa: BLE001 — auditar nunca rompe la lectura
                logger.warning("MCP: no se pudo escribir la auditoría", exc_info=True)

    @property
    def tools(self) -> list[MCPTool]:
        """N3-012: sin las herramientas de servidores cuyo cliente ya murió (la lista cacheada se filtra al leerla)."""
        return [t for t in self._all_tools
                if t.server_id == "builtin-fs" or t.server_id not in self._clients or self._alive(self._clients[t.server_id])]

    @property
    def has_external_tools(self) -> bool:
        """¿Hay algún conector MCP real conectado?

        `tools` incluye siempre las herramientas integradas de archivos
        (builtin-fs). Usarlo para decidir si activar el bucle de herramientas
        hacía que se activara en TODOS los mensajes, sin conectores: el modelo
        recibía dos mecanismos distintos para crear archivos y, como ese bucle
        iba sin streaming, cada respuesta era silencio hasta el final.
        """
        return any(getattr(t, "server_id", "") != "builtin-fs" for t in self.tools)

    @property
    def tools_for_llm(self) -> list[dict]:
        """Formato de herramientas compatible con el schema de Ollama/OpenAI."""
        return [
            {
                "type":     "function",
                "function": {
                    "name":        t.name,
                    "description": t.description,
                    "parameters":  t.input_schema,
                },
            }
            for t in self.tools
        ]

    def get_tools_summary(self) -> dict:
        """Resumen para el endpoint /api/mcp/status."""
        summary = {}
        for server_id, client in self._clients.items():
            summary[server_id] = {
                "connected": client.connected,
                "tools":     [t.name for t in client.tools],
                "count":     len(client.tools),
                "blocked":   sorted(self.blocked.get(server_id, {})),
            }
        return {
            "total_tools":   len(self.tools),
            "total_servers": len(self._clients),
            "servers":       summary,
        }

    async def shutdown(self):
        """Desconecta todos los servidores."""
        tasks = [c.disconnect() for c in self._clients.values()]
        await asyncio.gather(*tasks, return_exceptions=True)

    def _load_config(self) -> dict:
        path = Path(self._config_path)
        if not path.exists():
            logger.warning("config/mcp_servers.yaml no encontrado — MCP deshabilitado")
            return {"servers": {}}
        try:
            with path.open("r", encoding="utf-8") as f:
                from app.mcp import state as _state
                return _state.apply(yaml.safe_load(f) or {"servers": {}})
        except Exception as exc:
            logger.error(f"Error leyendo mcp_servers.yaml: {exc}")
            return {"servers": {}}
