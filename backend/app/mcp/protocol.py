"""
protocol.py — Implementación del protocolo MCP (Model Context Protocol).

MCP es un protocolo JSON-RPC 2.0 sobre stdio o HTTP/SSE.
Este módulo implementa el cliente MCP que Andromeda usa para
conectarse a servidores MCP externos.

Protocolo MCP:
  Cliente → Servidor: {"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}
  Servidor → Cliente: {"jsonrpc":"2.0","id":1,"result":{"tools":[...]}}

  Cliente → Servidor: {"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"read_file","arguments":{"path":"/tmp/x"}}}
  Servidor → Cliente: {"jsonrpc":"2.0","id":2,"result":{"content":[{"type":"text","text":"..."}]}}
"""

import asyncio
import json
import logging
import subprocess
from dataclasses import dataclass, field

logger = logging.getLogger("andromeda.mcp.protocol")

from app.mcp import elicitation as _elic          # noqa: E402 — AND-104
from app.mcp import structured as _st             # noqa: E402

try:
    from app.observability import diagnostics as diag
except Exception:                                        # pragma: no cover
    class _Nulo:                                         # el registro nunca es obligatorio
        @staticmethod
        def log(*a, **k): pass
        @staticmethod
        def is_enabled(): return False
    diag = _Nulo()



@dataclass
class MCPTool:
    """Herramienta disponible en un servidor MCP."""
    name: str
    description: str
    input_schema: dict
    server_id: str
    annotations: dict = field(default_factory=dict)      # las que DECLARA el servidor (readOnlyHint…): pistas, no garantías
    execution: dict = field(default_factory=dict)        # NEW-03: `execution.taskSupport` declarado (forbidden|optional|required)
    meta: dict = field(default_factory=dict)             # NEW-05: `_meta` de la herramienta (p. ej. `ui.resourceUri`), sin confiar en él
    output_schema: dict = field(default_factory=dict)    # AND-104: `outputSchema` declarado (2025-06-18); valida `structuredContent`

    def to_dict(self) -> dict:
        return {
            "name":         self.name,
            "description":  self.description,
            "input_schema": self.input_schema,
            "server_id":    self.server_id,
        }


@dataclass
class MCPResult:
    """Resultado de una llamada a una herramienta MCP."""
    tool_name:   str
    server_id:   str
    content:     list[dict]
    is_error:    bool = False
    error_msg:   str  = ""
    structured:  dict | None = None          # AND-104: `structuredContent` YA validado contra el `outputSchema` (si lo había)

    @property
    def text(self) -> str:
        """Extrae el texto de los content blocks."""
        parts = []
        for block in self.content:
            if block.get("type") == "text":
                parts.append(block.get("text", ""))
        return "\n".join(parts)


# F45 — variables base que un runtime (npx/uvx/node/python) necesita para
# funcionar. Todo lo demás del entorno del usuario (claves de AWS, GitHub, otras
# claves de conectores…) NO se hereda: solo lo que el conector declare.
_BASE_ENV = frozenset({
    "PATH", "HOME", "USER", "USERNAME", "LOGNAME", "SHELL", "TERM",
    "TMPDIR", "TEMP", "TMP", "LANG", "LANGUAGE", "LC_ALL", "LC_CTYPE", "TZ",
    # Windows
    "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "USERPROFILE",
    "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)",
    "HOMEDRIVE", "HOMEPATH", "COMPUTERNAME", "OS", "PROCESSOR_ARCHITECTURE",
    "NUMBER_OF_PROCESSORS",
    # Red corporativa / certificados
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE",
    "NODE_EXTRA_CA_CERTS",
})
_BASE_ENV_PREFIXES = ("NPM_CONFIG_", "UV_", "XDG_", "LC_")
_FROZEN_VARS = frozenset({"_MEIPASS", "_MEIPASS2", "LD_LIBRARY_PATH",
                          "DYLD_LIBRARY_PATH", "PYTHONHOME", "PYTHONPATH"})


def build_child_env(extra: dict | None = None, source: dict | None = None) -> dict:
    """Entorno mínimo para el proceso de un conector MCP (F45).

    Solo variables base del runtime/red + `extra`, que es lo que el conector
    declara (`env` y `requires_key` de su entrada en mcp_servers.yaml).
    """
    import os
    source = os.environ if source is None else source
    env: dict[str, str] = {}
    for key, value in source.items():
        up = key.upper()
        if up in _FROZEN_VARS:
            continue
        if up in _BASE_ENV or up.startswith(_BASE_ENV_PREFIXES):
            env[key] = value
    # S16: lo que declara el conector (o una clave guardada) no puede cambiar cómo arranca el proceso.
    from app.security.secrets_store import is_dangerous_env
    for k, v in (extra or {}).items():
        if is_dangerous_env(k):
            import logging
            logging.getLogger("andromeda.mcp").warning(f"Variable «{k}» ignorada en el entorno del conector (S16)")
            continue
        env[k] = str(v)
    from app.platform_support.env import _denied                    # P51: lo marcado «deny» en los ajustes no llega nunca
    for k in [k for k in env if k.upper() in _denied()]:
        env.pop(k, None)
    return env


# F49 — versiones del protocolo que sabemos hablar, de la más nueva a la más antigua. «2026-07-28» (sin estado, con
# `_meta` por petición y `resultType`) se contrastó (18.4) con el changelog oficial, `server/discover` y el transporte
# stdio; ver docs/MCP-2026-07-28-CONTRASTE.md. NO probado contra un servidor real de esa versión: solo contra nuestro
# servidor falso. No se soporta MRTR (`input_required`), `subscriptions/listen`, tareas, HTTP ni OAuth.
PROTOCOL_VERSIONS = ("2026-07-28", "2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
METHOD_NOT_FOUND = -32601
OPTIONAL_METHODS = frozenset({"server/discover", "prompts/list"})   # su «no existe» es el fallback previsto a `initialize`, no un fallo
INITIALIZE_VERSION = "2025-11-25"      # lo que ofrecemos en `initialize` (la más nueva verificada)
STATELESS_VERSION = "2026-07-28"
META_NS = "io.modelcontextprotocol/"          # espacio de nombres de las claves de `_meta` (changelog 2026-07-28)
UNSUPPORTED_VERSION_CODE = -32022             # UnsupportedProtocolVersionError (tras la renumeración de 2026-07-28)
import contextvars as _cv  # noqa: E402
TRACE_CONTEXT: _cv.ContextVar[str] = _cv.ContextVar("mcp_traceparent", default="")
_TTL_MAX_MS = 24 * 3600 * 1000
_MAX_TOOL_PAGES = 20
STDOUT_LINE_LIMIT = 16 << 20     # ola6-A: tope por línea JSON-RPC del servidor (acota memoria ante un servidor hostil)
_ERROR_MAX_CHARS = 1000          # N3-009: tope del motivo de error que devuelve un servidor


def sort_tools(tools):
    """Orden determinista (servidor, nombre): la lista que ve el modelo no cambia entre arranques, así que el prefijo
    del prompt se puede reutilizar."""
    return sorted(tools, key=lambda t: (getattr(t, "server_id", ""), getattr(t, "name", "")))


class MCPStdioClient:
    """
    Cliente MCP sobre stdio.
    Arranca un servidor MCP como subproceso y se comunica
    con él por stdin/stdout usando JSON-RPC 2.0.
    """

    def __init__(self, server_id: str, command: list[str], env: dict | None = None):
        self.server_id  = server_id
        self.command    = command
        self.env        = env
        self._process:  subprocess.Popen | None = None
        self._tools:    list[MCPTool] = []
        self._req_id    = 0
        self._lock      = asyncio.Lock()
        self._connected = False
        # Motivo del último fallo de conexión, para poder explicárselo al
        # usuario en la UI en lugar de un genérico "sin conectar".
        self.last_error: str = ""
        self.protocol_version: str = ""          # la negociada con el servidor
        self.server_info: dict = {}
        self.last_rpc_error: dict | None = None      # último error JSON-RPC (para distinguir error moderno de servidor antiguo)
        self._incompatible: list[str] = []           # versiones que ofrece un servidor moderno con el que no coincidimos
        self._tools_expire: float = 0.0          # monotonic; 0 = sin caducidad conocida
        self.server_capabilities: dict | None = None   # las que declara el servidor (None = no las dijo)
        self._prompts:  list[dict] = []          # `prompts/list` saneado (mcp/prompts.py)
        # NEW-56: con perfil de aislamiento el proceso NO hereda el entorno de Andromeda (solo PATH/LANG/HOME de su carpeta
        # propia + lo declarado) y arranca en su carpeta de trabajo propia.
        self.isolated_env: dict | None = None
        self.cwd: str | None = None
        self._prompts_loaded = False

    async def connect(self) -> bool:
        """Arranca el servidor MCP y hace el handshake inicial.

        N3-010: si el intento NO acaba conectado (handshake fallido, versión incompatible, excepción o cancelación) se limpia al
        momento lo que se haya creado (proceso y su grupo, tarea de stderr, contenedor): el dueño solo recibe un cliente vivo si
        devuelve True. Antes los retornos False dejaban el hijo vivo hasta el cierre global de la app."""
        try:
            ok = await self._connect_impl()
        except BaseException:                                     # incluye CancelledError
            await self._cleanup_failed_connect()
            raise
        if not ok:
            await self._cleanup_failed_connect()
        return ok

    async def _cleanup_failed_connect(self) -> None:
        if self._process is None and not getattr(self, "cleanup_argv", None):
            return
        try:
            await asyncio.shield(self.disconnect())
        except BaseException:                                     # noqa: BLE001 — limpiar nunca tapa el fallo original
            logger.debug(f"MCP [{self.server_id}]: limpieza tras conexión fallida incompleta", exc_info=True)

    async def _connect_impl(self) -> bool:
        try:
            import os
            import shutil
            import subprocess as _sp
            import sys as _sys
            # F45: entorno MÍNIMO (variables base del runtime + solo lo que el
            # conector declara). Además se descartan las variables que
            # PyInstaller inyecta, que apuntan a librerías del bundle.
            if self.isolated_env is not None:
                env = build_child_env(self.env, source=self.isolated_env)   # base = solo el entorno aislado (sin herencia)
                env.update({k: v for k, v in self.isolated_env.items() if k in ("HOME", "TMPDIR", "LANG", "USERPROFILE", "TEMP", "TMP")})
            else:
                env = build_child_env(self.env)

            # Las apps GUI empaquetadas (.app de macOS, .exe) arrancan con un PATH
            # mínimo que NO incluye donde viven npx/uvx (Homebrew, ~/.local/bin, nvm…).
            # Lo ampliamos para que los servidores MCP se encuentren y arranquen.
            from app.platform_support import paths as _paths              # CORE-01: el mismo PATH ampliado en todas partes
            env["PATH"] = _paths.search_path(environ={"PATH": env.get("PATH", "")})

            flags = _sp.CREATE_NO_WINDOW if _sys.platform == "win32" else 0
            _si = None
            if _sys.platform == "win32":
                _si = _sp.STARTUPINFO(); _si.dwFlags |= _sp.STARTF_USESHOWWINDOW; _si.wShowWindow = _sp.SW_HIDE
            # En Windows "npx" es "npx.cmd": resolver la ruta real del ejecutable.
            # Usamos el PATH ampliado para localizarlo también en macOS/Linux.
            cmd = list(self.command)
            resolved = shutil.which(cmd[0], path=env["PATH"])
            if resolved:
                cmd[0] = resolved
            else:
                runtime = "Node.js (npx)" if cmd[0].startswith("npx") else (
                    "uv (uvx)" if cmd[0].startswith("uvx") else cmd[0])
                self.last_error = (
                    f"No se encontró '{cmd[0]}'. Instala {runtime} y reinicia Andromeda.")
                logger.warning(f"MCP [{self.server_id}]: {self.last_error}")
                return False
            self._process = await asyncio.create_subprocess_exec(
                *cmd,
                stdin  = asyncio.subprocess.PIPE,
                stdout = asyncio.subprocess.PIPE,
                stderr = asyncio.subprocess.PIPE,
                limit  = STDOUT_LINE_LIMIT,      # ola6-A: el defecto de asyncio (64 KiB) descartaba toda respuesta mayor; con tope explícito
                env    = env,
                cwd    = self.cwd,
                creationflags = flags | (getattr(_sp, "CREATE_NEW_PROCESS_GROUP", 0) if _sys.platform == "win32" else 0),
                startupinfo = _si,
                start_new_session = _sys.platform != "win32",   # S29: grupo propio para cerrar también a sus hijos
            )
            self._closed = False
            from app.core import processes as _procs              # CORE-05: registro central, se cierra al salir
            _procs.register(self._process, f"mcp:{self.server_id}", group=True)
            # S29: drenar stderr siempre (si el servidor escribe mucho y nadie lee, el pipe se llena y se bloquea).
            self.stderr_tail = bytearray()
            self._stderr_task = asyncio.create_task(self._drain_stderr())
            # Handshake. 1) `server/discover` (servidores sin estado, 2026-07-28), con poco plazo: uno anterior
            # contesta «método no encontrado» o calla. 2) `initialize` con la versión más nueva que verificamos; el
            # servidor responde con la suya y la aceptamos si la conocemos.
            descubierto = await self._discover()
            if self._incompatible:
                self.last_error = (f"El servidor solo habla las versiones MCP {', '.join(self._incompatible) or 'desconocidas'}; "
                                   f"esta versión soporta {', '.join(PROTOCOL_VERSIONS)}.")
                logger.warning(f"MCP [{self.server_id}]: {self.last_error}")
                await self.disconnect()
                return False
            resp = None
            if descubierto != STATELESS_VERSION:         # 2026-07-28 ELIMINÓ `initialize`: no se envía a un servidor sin estado
                from app.platform_support import timeouts as _to         # CORE-08: plazo de ARRANQUE (incluye la descarga de npx/uvx)
                resp = await self._request("initialize", {
                    "protocolVersion": INITIALIZE_VERSION,
                    "capabilities":    _elic.ELICITATION.client_capabilities(),   # AND-104: `elicitation` solo si hay interfaz
                    "clientInfo":      {"name": "andromeda", "version": "1.0.0"},
                }, timeout=_to.get("MCP_START_S"))
            if not resp and not descubierto and (self.last_rpc_error or {}).get("code") == UNSUPPORTED_VERSION_CODE:
                # 13-dic (informe de diagnóstico: pandoc): el servidor es sin estado (2026-07-28) pero tardó en arrancar y el
                # `server/discover` corto caducó; luego rechazó `initialize` con -32022. Se repite el descubrimiento con el
                # plazo de arranque en vez de dar el servidor por roto.
                from app.platform_support import timeouts as _to
                logger.info(f"MCP [{self.server_id}]: rechaza initialize (-32022); se repite server/discover con el plazo de arranque")
                descubierto = await self._discover(timeout=_to.get("MCP_START_S"))
                if self._incompatible:
                    self.last_error = (f"El servidor solo habla las versiones MCP {', '.join(self._incompatible) or 'desconocidas'}; "
                                       f"esta versión soporta {', '.join(PROTOCOL_VERSIONS)}.")
                    logger.warning(f"MCP [{self.server_id}]: {self.last_error}")
                    await self.disconnect()
                    return False
            if not resp and descubierto:
                resp = {"protocolVersion": descubierto, "serverInfo": self.server_info}   # sin estado: no hay initialize
            if not resp:
                # El proceso arrancó pero no completó el handshake. Su stderr
                # suele decir exactamente por qué (falta una clave, paquete no
                # encontrado, versión incompatible…). Sin esto el usuario solo
                # ve "sin conectar" y no tiene ninguna pista.
                await asyncio.sleep(0.2)                    # deja que el drenaje recoja lo último que escribió
                detail = self.stderr_text()[-600:].strip()
                self.last_error = detail.splitlines()[-1][:200] if detail else (
                    "El servidor no respondió al handshake inicial.")
                logger.warning(f"MCP [{self.server_id}]: {self.last_error}")
                return False
            version = str(resp.get("protocolVersion") or INITIALIZE_VERSION)
            if version not in PROTOCOL_VERSIONS:
                self.last_error = (f"El servidor usa el protocolo MCP {version}, que esta versión no sabe hablar "
                                   f"(soporta {', '.join(PROTOCOL_VERSIONS)}).")
                logger.warning(f"MCP [{self.server_id}]: {self.last_error}")
                await self.disconnect()
                return False
            self.protocol_version = version
            if isinstance(resp.get("capabilities"), dict):
                self.server_capabilities = resp["capabilities"]
            self.server_info = resp.get("serverInfo") if isinstance(resp.get("serverInfo"), dict) else self.server_info

            # Notificar initialized (solo con handshake; el modo sin estado no lo tiene)
            if version != STATELESS_VERSION:
                await self._notify("notifications/initialized", {})

            # Listar herramientas disponibles
            await self._load_tools()
            if self.supports_prompts:                       # solo si el servidor los DECLARA: nada de peticiones a ciegas al conectar
                try:
                    await self.list_prompts(force=True)
                except Exception:                           # noqa: BLE001 — los prompts son accesorios; nunca estropean la conexión
                    logger.debug(f"MCP [{self.server_id}]: no se pudieron listar los prompts", exc_info=True)

            self._connected = True
            return True

        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"[:200]
            logger.error(f"MCP [{self.server_id}] connect error: {exc}")
            return False

    async def call_tool(self, tool_name: str, arguments: dict) -> MCPResult:
        """Llama a una herramienta del servidor MCP."""
        if not self._connected:
            return MCPResult(
                tool_name=tool_name, server_id=self.server_id,
                content=[], is_error=True, error_msg="Servidor no conectado"
            )
        try:
            import time as _t
            _t0 = _t.perf_counter()
            from app.platform_support import timeouts as _to         # CORE-08: plazo de LLAMADA
            resp = await self._request("tools/call", {
                "name":      tool_name,
                "arguments": arguments,
            }, timeout=_to.get("MCP_CALL_S"))
            diag.log("mcp", f"herramienta {self.server_id}.{tool_name}",
                     data={"argumentos_chars": len(str(arguments)),
                           "respondio": resp is not None},
                     detail=str(resp)[:800] if resp else "sin respuesta", private=True,
                     duration_ms=(_t.perf_counter() - _t0) * 1000,
                     level="success" if resp else "error")
            if resp is None:
                return MCPResult(tool_name=tool_name, server_id=self.server_id,
                                 content=[], is_error=True, error_msg="Sin respuesta")

            # 2026-07-28: `resultType` ausente = «complete». `input_required` pide una interacción con el usuario
            # (elicitation/sampling) que esta versión no ofrece: se dice claro en vez de fingir un resultado.
            rtype = resp.get("resultType", "complete")
            if rtype == "input_required":
                return MCPResult(tool_name=tool_name, server_id=self.server_id, content=[], is_error=True,
                                 error_msg="El servidor necesita una interacción (input_required) que Andromeda "
                                           "todavía no admite.")
            content  = resp.get("content", [])
            is_error = resp.get("isError", False) is True
            if not isinstance(content, list):
                content = []
            res = MCPResult(tool_name=tool_name, server_id=self.server_id, content=content, is_error=is_error)
            # AND-104: con `outputSchema` declarado, `structuredContent` se valida ANTES de dárselo al modelo; si incumple, se rechaza.
            _tool = next((t for t in self._tools if t.name == tool_name), None)
            _sc = resp.get("structuredContent")
            _motivo = _st.check_structured(getattr(_tool, "output_schema", None), _sc, is_error=is_error)
            if _motivo:
                return MCPResult(tool_name=tool_name, server_id=self.server_id, content=[], is_error=True,
                                 error_msg="Resultado rechazado: " + _motivo)
            if isinstance(_sc, dict) and not is_error:
                res.structured = _sc
            if is_error:
                # N3-009: el motivo que dio el servidor no se pierde: saneado (claves, rutas personales), acotado y marcado como suyo.
                from app.security.log_redaction import sanitize
                detalle = sanitize(res.text or "").strip()[:_ERROR_MAX_CHARS]
                res.error_msg = ("El servidor devolvió un error: " + detalle) if detalle else "El servidor devolvió un error sin detalle."
            return res
        except Exception as exc:
            return MCPResult(tool_name=tool_name, server_id=self.server_id,
                             content=[], is_error=True, error_msg=str(exc))

    @property
    def tools(self) -> list[MCPTool]:
        return self._tools

    @property
    def connected(self) -> bool:
        if self._connected and self._process is not None and self._process.returncode is not None:
            self._connected = False                          # 18.4: el proceso terminó solo; no se finge seguir conectado
            self.last_error = f"El servidor MCP terminó inesperadamente (código {self._process.returncode})."
        return self._connected

    STDERR_MAX = 8192

    async def _drain_stderr(self) -> None:
        """S29: lee stderr continuamente a un búfer circular de 8 KB (visible en diagnóstico con `stderr_text()`)."""
        proc = self._process
        try:
            while proc and proc.stderr:
                trozo = await proc.stderr.read(4096)
                if not trozo:
                    return
                self.stderr_tail.extend(trozo)
                if len(self.stderr_tail) > self.STDERR_MAX:
                    del self.stderr_tail[:len(self.stderr_tail) - self.STDERR_MAX]
        except (asyncio.CancelledError, Exception):     # noqa: BLE001 — un fallo de lectura no tumba el cliente
            return

    def stderr_text(self) -> str:
        return bytes(getattr(self, "stderr_tail", b"")).decode("utf-8", "replace")

    def _signal_group(self, kill: bool) -> None:
        """TERM (o KILL) al proceso y, en macOS/Linux, a todo su grupo (npx → node, uvx → python…)."""
        import os
        import signal
        import sys
        proc = self._process
        if proc is None:
            return
        if sys.platform == "win32" and proc.returncode is not None:
            return
        try:
            if sys.platform != "win32":                    # aunque el líder ya saliera, sus hijos siguen en el grupo
                os.killpg(proc.pid, signal.SIGKILL if kill else signal.SIGTERM)
                return
        except (ProcessLookupError, PermissionError, OSError):
            pass
        try:
            proc.kill() if kill else proc.terminate()
        except (ProcessLookupError, OSError):
            pass

    async def disconnect(self):
        if self._process and not getattr(self, "_closed", False):
            # Cierre ordenado: cerrar stdin y esperar; después TERM al grupo, 3 s; después KILL al grupo (S29).
            try:
                if self._process.stdin:
                    self._process.stdin.close()
                await asyncio.wait_for(self._process.wait(), timeout=2.0)
            except Exception:
                pass
            self._signal_group(kill=False)                 # también si ya salió: limpia hijos huérfanos del grupo
            if self._process.returncode is None:
                try:
                    await asyncio.wait_for(self._process.wait(), timeout=3.0)
                except Exception:
                    self._signal_group(kill=True)
                    try:
                        await asyncio.wait_for(self._process.wait(), timeout=2.0)
                    except Exception:
                        pass
            t = getattr(self, "_stderr_task", None)
            if t and not t.done():
                t.cancel()
            from app.core import processes as _procs
            _procs.unregister(self._process)
            self._closed = True                                # N3-010: un segundo disconnect no repite el cierre
        pendientes, self.cleanup_argv = list(getattr(self, "cleanup_argv", None) or []), []
        for argv in pendientes:                                     # P38: kill + rm del contenedor (una sola vez)
            try:
                from app.platform_support.env import CONTAINER, build_child_env
                p = await asyncio.create_subprocess_exec(*argv, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                                                         env=build_child_env("mcp-limpieza", CONTAINER))
                await asyncio.wait_for(p.wait(), timeout=10)
            except Exception:                                 # noqa: BLE001 — limpiar nunca rompe el cierre
                pass
        self._connected = False

    async def _discover(self, timeout: float | None = None) -> str:
        """`server/discover` (sin estado). Devuelve la versión más nueva que ambos hablamos, o «». Esquema NO verificado:
        se aceptan `supportedVersions` (lista) o `protocolVersion`, y cualquier fallo cuenta como «no lo soporta»."""
        from app.platform_support import timeouts as _to
        r = await self._request("server/discover", {}, timeout=timeout or _to.get("MCP_DISCOVER_S"))
        if not isinstance(r, dict):
            err = self.last_rpc_error or {}
            if err.get("code") == UNSUPPORTED_VERSION_CODE:
                # Error moderno reconocido: el servidor habla el protocolo nuevo pero no nuestra versión.
                # No se cae a `initialize` (spec): se elige de su lista o se rechaza con un mensaje claro.
                data = err.get("data") if isinstance(err.get("data"), dict) else {}
                lista = data.get("supported") or data.get("supportedVersions") or []
                comun = next((v for v in PROTOCOL_VERSIONS if isinstance(lista, list) and v in lista), "")
                if not comun:
                    self._incompatible = [str(v) for v in lista] if isinstance(lista, list) else []
                return comun
            return ""      # cualquier otro error o silencio = servidor antiguo → initialize
        ofrecidas = r.get("supportedVersions") or ([r["protocolVersion"]] if r.get("protocolVersion") else [])
        meta = r.get("_meta") if isinstance(r.get("_meta"), dict) else {}
        if isinstance(r.get("capabilities"), dict):
            self.server_capabilities = r["capabilities"]
        info = meta.get(META_NS + "serverInfo") or r.get("serverInfo")      # el spec lo pone en _meta; aceptamos también el legado
        if isinstance(info, dict):
            self.server_info = info
        return next((v for v in PROTOCOL_VERSIONS if isinstance(ofrecidas, list) and v in ofrecidas), "")

    async def _load_tools(self) -> bool:
        """`tools/list` con paginación; deja el orden determinista y respeta `ttlMs` si el servidor lo indica.

        N3-013: SOLO un listado COMPLETO (todas las páginas, sin cursor repetido ni tope de páginas alcanzado) sustituye al
        anterior, aunque sea vacío (`[a]` → `[]` retira `a`). Una página fallida, un cursor repetido o un listado cortado deja la
        lista anterior como obsoleta (stale: se reintenta pronto) y NO se certifica un parcial. Devuelve si el snapshot fue completo."""
        import time as _t
        tools: list[MCPTool] = []
        cursor, ttl, completo, vistos = None, None, False, set()
        for _ in range(_MAX_TOOL_PAGES):
            from app.platform_support import timeouts as _to
            resp = await self._request("tools/list", {"cursor": cursor} if cursor else {}, timeout=_to.get("MCP_LIST_S"))
            if not isinstance(resp, dict) or not isinstance(resp.get("tools"), list):
                break
            tools += [MCPTool(name=t["name"], description=t.get("description", ""),
                              input_schema=t.get("inputSchema", {}), server_id=self.server_id,
                              annotations=t.get("annotations") if isinstance(t.get("annotations"), dict) else {},
                              execution=t.get("execution") if isinstance(t.get("execution"), dict) else {},
                              meta=t.get("_meta") if isinstance(t.get("_meta"), dict) else {},
                              output_schema=t.get("outputSchema") if isinstance(t.get("outputSchema"), dict) else {})
                      for t in resp["tools"] if isinstance(t, dict) and isinstance(t.get("name"), str) and t.get("name")]
            if isinstance(resp.get("ttlMs"), (int, float)) and resp["ttlMs"] > 0:
                ttl = min(float(resp["ttlMs"]), _TTL_MAX_MS)
            cursor = resp.get("nextCursor")
            if not cursor:
                completo = True
                break
            if not isinstance(cursor, str) or cursor in vistos:
                break                                              # cursor repetido o no válido: no se certifica
            vistos.add(cursor)
        self.tools_snapshot_ok = completo
        if completo:
            self._tools = sort_tools(tools)
            logger.info(f"MCP [{self.server_id}]: {len(self._tools)} herramientas disponibles")
            self._tools_expire = (_t.monotonic() + ttl / 1000.0) if ttl else 0.0
        else:
            logger.warning(f"MCP [{self.server_id}]: listado de herramientas incompleto; se conserva el anterior como obsoleto")
            self._tools_expire = _t.monotonic()                   # ya caducado: se reintenta en el próximo refresco
        return completo

    def tools_stale(self) -> bool:
        import time as _t
        return bool(self._tools_expire) and _t.monotonic() >= self._tools_expire

    async def refresh_tools(self, force: bool = False) -> bool:
        """Vuelve a pedir `tools/list` solo si caducó (o `force`). True si se refrescó."""
        if not self._connected or not (force or self.tools_stale()):
            return False
        return await self._load_tools()

    # ── Prompts (prompts/list, prompts/get) ───────────────────────────────────

    @property
    def supports_prompts(self) -> bool | None:
        """True/False si el servidor declaró (o no) la capacidad `prompts`; None si no declaró capacidades (se puede probar)."""
        caps = self.server_capabilities
        return None if caps is None else isinstance(caps.get("prompts"), dict)

    @property
    def prompts(self) -> list[dict]:
        return self._prompts

    async def list_prompts(self, force: bool = False) -> list[dict]:
        """`prompts/list` con paginación acotada; resultado saneado y en caché. Servidor sin la capacidad → []."""
        from app.mcp import prompts as _pr
        if not self._connected and not force:
            return []
        if self._prompts_loaded and not force:
            return self._prompts
        if self.supports_prompts is False:
            self._prompts, self._prompts_loaded = [], True
            return []
        from app.platform_support import timeouts as _to
        items, cursor = [], None
        for _ in range(_pr.MAX_PAGES):
            resp = await self._request("prompts/list", {"cursor": cursor} if cursor else {}, timeout=_to.get("MCP_LIST_S"))
            if not isinstance(resp, dict):
                break
            items += resp.get("prompts") if isinstance(resp.get("prompts"), list) else []
            cursor = resp.get("nextCursor")
            if not cursor or len(items) >= _pr.MAX_PROMPTS * 2:
                break
        self._prompts, self._prompts_loaded = _pr.normalize_listing(items), True
        return self._prompts

    async def get_prompt(self, name: str, arguments: dict[str, str]) -> dict | None:
        """`prompts/get` → resultado crudo (el llamador lo sanea con `prompts.compose_draft`) o None si falló."""
        if not self._connected:
            return None
        from app.platform_support import timeouts as _to
        return await self._request("prompts/get", {"name": name, "arguments": arguments}, timeout=_to.get("MCP_CALL_S"))

    async def request(self, method: str, params: dict, timeout: float = 30.0) -> dict | None:
        """NEW-03/05: petición genérica para los adaptadores (tareas, recursos de interfaz). None = sin respuesta o error
        (el error queda en `last_rpc_error`). No conectado → None sin escribir en el proceso."""
        if not self._connected:
            return None
        return await self._request(method, params, timeout=timeout)

    # ── Internals ─────────────────────────────────────────────────────────────

    def _with_meta(self, method: str, params: dict) -> dict:
        """En el modo sin estado cada petición lleva su contexto en `_meta` (no hay sesión que lo recuerde)."""
        if method == "server/discover":
            # El spec exige `_meta` también en discover: versión preferida, clientInfo y capacidades.
            meta = dict(params.get("_meta") or {})
            meta.setdefault(META_NS + "protocolVersion", STATELESS_VERSION)
            meta.setdefault(META_NS + "clientInfo", {"name": "andromeda", "version": "1.0.0"})
            meta.setdefault(META_NS + "clientCapabilities", {})
            return {**params, "_meta": meta}
        if self.protocol_version != STATELESS_VERSION or method == "initialize":
            return params
        meta = dict(params.get("_meta") or {})
        # Claves con espacio de nombres, según el changelog oficial 2026-07-28 (SEP-2575): `io.modelcontextprotocol/…`.
        meta.setdefault(META_NS + "protocolVersion", STATELESS_VERSION)
        meta.setdefault(META_NS + "clientCapabilities", {})
        meta.setdefault(META_NS + "clientInfo", {"name": "andromeda", "version": "1.0.0"})
        tp = TRACE_CONTEXT.get()
        if tp and "traceparent" not in meta:                  # contexto de traza OpenTelemetry (SEP-414): solo el identificador, nunca contenido
            meta["traceparent"] = tp
        return {**params, "_meta": meta}

    async def _request(self, method: str, params: dict, timeout: float = 30.0) -> dict | None:
        """Envía un request JSON-RPC y espera la respuesta."""
        params = self._with_meta(method, params)
        async with self._lock:
            self._req_id += 1
            req_id = self._req_id
            msg = json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})

            try:
                self._process.stdin.write((msg + "\n").encode())
                await self._process.stdin.drain()

                # Leer hasta encontrar LA respuesta a esta petición.
                #
                # Antes, si llegaba un mensaje con otro id (una notificación del
                # servidor o una respuesta desfasada tras un timeout), se
                # devolvía None dejando el mensaje correcto en el buffer: a
                # partir de ahí, cada llamada leía la respuesta de la anterior y
                # el servidor quedaba inutilizable hasta reconectar.
                data = None
                import time as _time
                limite = _time.monotonic() + timeout          # S29: plazo TOTAL, no «10 líneas»
                while True:
                    restante = limite - _time.monotonic()
                    if restante <= 0:
                        raise asyncio.TimeoutError
                    line = await asyncio.wait_for(self._process.stdout.readline(), timeout=restante)
                    if not line:
                        return None
                    try:
                        mensaje = json.loads(line.decode().strip())
                    except json.JSONDecodeError:
                        continue             # línea de log del servidor: ignorar
                    if mensaje.get("id") == req_id and "method" not in mensaje:
                        data = mensaje
                        break
                    if "method" in mensaje and mensaje.get("id") is not None:
                        # S29: petición del SERVIDOR al cliente (sampling, roots…): no la soportamos → -32601, sin quedarse colgado.
                        # AND-104: `elicitation/create` sí se atiende; el tiempo que tarda el usuario NO gasta el plazo de la llamada.
                        if mensaje.get("method") == _elic.METHOD:
                            _t0 = _time.monotonic()
                            respuesta = {"jsonrpc": "2.0", "id": mensaje["id"],
                                         **await _elic.ELICITATION.handle(self.server_id, mensaje.get("params"))}
                            limite += _time.monotonic() - _t0
                        else:
                            respuesta = {"jsonrpc": "2.0", "id": mensaje["id"],
                                         "error": {"code": METHOD_NOT_FOUND, "message": "Método no soportado por Andromeda"}}
                        self._process.stdin.write((json.dumps(respuesta) + "\n").encode())
                        await self._process.stdin.drain()
                        continue
                    logger.debug(f"MCP [{self.server_id}]: descartado mensaje "
                                 f"id={mensaje.get('id')} (esperaba {req_id})")
                if data is None:
                    logger.warning(f"MCP [{self.server_id}]: sin respuesta para {method}")
                    return None

                self.last_rpc_error = None
                if "error" in data:
                    self.last_rpc_error = data["error"] if isinstance(data["error"], dict) else {"message": str(data["error"])}
                    if self.last_rpc_error.get("code") == METHOD_NOT_FOUND and method in OPTIONAL_METHODS:
                        logger.debug(f"MCP [{self.server_id}]: {method} no existe (servidor anterior; se usa initialize)")
                    else:
                        logger.error(f"MCP [{self.server_id}] error en {method}: {data['error']}")
                    return None

                return data.get("result")

            except asyncio.TimeoutError:
                logger.error(f"MCP [{self.server_id}] timeout en {method}")
                await self._notify("notifications/cancelled", {"requestId": req_id, "reason": "timeout"})     # 18.4: avisar al servidor
                return None
            except asyncio.CancelledError:
                await self._notify("notifications/cancelled", {"requestId": req_id, "reason": "cancelled"})    # el trabajo se canceló
                raise
            except Exception as exc:
                logger.error(f"MCP [{self.server_id}] request error: {exc}")
                return None

    async def _notify(self, method: str, params: dict):
        """Envía una notificación (sin esperar respuesta)."""
        try:
            msg = json.dumps({"jsonrpc": "2.0", "method": method, "params": params})
            self._process.stdin.write((msg + "\n").encode())
            await self._process.stdin.drain()
        except Exception:
            pass
