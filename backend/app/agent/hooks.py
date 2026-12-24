"""hooks.py — ganchos mínimos de usuario (maestro 1.2 §9.7.7; AND-77).

Cuatro eventos: `session_start` (al abrir la sesión/tarea, antes del primer turno), `pre_tool` (antes de ejecutar una herramienta YA
autorizada), `post_tool` (después) y `stop` (antes de dar la respuesta final).
Cada gancho es un comando (sin shell, en el aislamiento del sistema) que recibe JSON por la entrada estándar:
    {"event": "pre_tool", "tool": "write_file", "args": {...}, "cwd": "/ruta/proyecto"}
Código de salida:  0 = sigue · 2 = BLOQUEA (pre_tool: la herramienta no se ejecuta; stop: el modelo recibe el motivo y sigue, una vez) ·
cualquier otro = aviso visible, no bloquea · tiempo agotado = aviso, no bloquea.
AND-77 · gancho de SEGURIDAD (`"security": true`, por defecto false = comportamiento anterior): FALLA CERRADO. Si el comando/endpoint
supera su plazo o no puede ejecutarse, el evento se BLOQUEA (pre_tool: la herramienta no corre; stop: el modelo recibe el motivo;
session_start: el arranque debe detenerse). Los no marcados siguen como aviso. Un gancho de seguridad no puede ser asíncrono (no podría
bloquear). Un código de salida distinto de 0/2 sigue siendo aviso incluso en los de seguridad (el script corrió y no pidió bloquear).

CONTRATO ÚNICO de ganchos (dos motores, una semántica):
  · `agent/hooks.py` (este) = ganchos de USUARIO: comandos/endpoint local declarados en `hooks.json`, tras la política y la aprobación.
  · `core/hooks.py` = ganchos INTERNOS: funciones locales registradas por el código (seguridad, telemetría, plugins).
  | evento         | usuario (este motor)  | interno (core)                                                                          |
  | session_start | sí (AND-77)           | sí                                                                                      |
  | pre_tool      | sí                    | sí (pre_tool)                                                                           |
  | post_tool     | sí                    | sí                                                                                      |
  | stop          | sí                    | equivalente: `post_turn`                                                                |
  Resultado: permitir (0 / `allow`) · bloquear (2 / `block` / `deny`) · aviso (otro código / fallo de un gancho no marcado).
  `modify` SOLO existe en el motor interno y SOLO en `pre_tool` (fusiona `patch` en los argumentos y el pipeline de permisos corre
  DESPUÉS); los ganchos de usuario no modifican nada (reciben una copia serializada). En `post_tool` NADIE puede modificar el
  resultado ya producido: a lo sumo bloquear/retener (interno) o comentar (usuario: su salida llega como dato envuelto). Por eso un
  gancho «formatea el archivo tras la edición» actúa sobre el DISCO (el formateador reescribe el fichero), no sobre el resultado.
  Fallo/plazo: `security` → cierra (bloquea) · resto → aviso y sigue (en ambos motores). Sin ganchos LLM en controles obligatorios.
Reglas de seguridad (por qué es así):
  · La configuración vive en la carpeta de datos del usuario (`hooks.json`), NUNCA en el repositorio: un repo ajeno no puede traer ganchos.
  · Solo funcionan en carpetas de confianza (la misma regla que ANDROMEDA.md).
  · Un gancho solo puede RESTRINGIR: corre después de la política y de la aprobación, así que no puede conceder lo que se denegó.
  · La salida del gancho llega al modelo como dato (envuelta), no como orden.
  · Máximo 20 ganchos, 60 s cada uno; los comandos con rutas fuera del proyecto o bloqueados por `assess_command` se descartan al cargar.
NEW-66:
  · `mode: "async"` (solo pre_tool/post_tool): se lanza en segundo plano con su plazo y NO detiene el turno; su resultado llega
    como evento `hook_async` (dato no confiable, envuelto). No puede bloquear (un 2 queda como aviso). Se cancela al cancelar la
    tarea (`cancel_async`, que el bucle llama al ver la cancelación) y al acabar el plazo.
  · `mcp: {"server", "tool"}`: el gancho se dispara SOLO para esa herramienta MCP (`mcp__<servidor>__<herramienta>`), sin comodines.
  · `url` en lugar de `command`: POST JSON a un endpoint que debe ser loopback (127.0.0.1/localhost/[::1]) Y estar declarado en
    `endpoints` de hooks.json; sin redirecciones. Respuesta `{"decision": "block", "message": …}` bloquea (solo síncrono).
  · Un gancho nunca cambia argumentos (recibe una copia serializada) ni amplía permisos; sus fallos son avisos y nunca ocultan el
    resultado de la herramienta.
"""
from __future__ import annotations

import asyncio
import copy
import fnmatch
import json
import logging
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

log = logging.getLogger("andromeda.hooks")

from app.core.hook_events import NEW_EVENTS, NEW_NON_TOOL, ON_FAILURE, if_matches, validate_if   # CC-02

EVENTS = ("session_start", "pre_tool", "post_tool", "stop") + NEW_EVENTS      # CC-02: + pre_compact, model_change, subagent_start, permission_request, config_change
NON_TOOL_EVENTS = ("session_start", "stop") + NEW_NON_TOOL     # sin herramienta asociada: ni `match` ni `mcp` ni `if`, ni modo asíncrono
MAX_HOOKS = 20
MAX_TIMEOUT = 60.0
DEFAULT_TIMEOUT = 10.0
BLOCK_CODE = 2


@dataclass
class Hook:
    event: str
    command: str
    match: str = "*"                         # nombres de herramienta separados por «|» (admite comodines); solo para pre/post
    timeout: float = DEFAULT_TIMEOUT
    project: str | None = None               # ruta del proyecto al que se aplica; None = todos los de confianza
    mode: str = "sync"                       # NEW-66: sync | async (async: no bloquea el turno, resultado como evento)
    mcp: dict | None = None                  # NEW-66: {"server", "tool"} → solo esa herramienta MCP
    url: str = ""                            # NEW-66: endpoint local declarado (en lugar de command)
    security: bool = False                   # AND-77: gancho de seguridad → plazo agotado / no ejecutable = BLOQUEA (falla cerrado)
    when: str = ""                           # CC-02: filtro `if` («run_command(git *)», «write_file(@path=docs/*)»); JSON: clave "if" o "when"
    on_failure: str = "warn"                 # CC-02: «warn» | «block»: con «block», fallo/plazo/código ≠ 0,2 BLOQUEA (solo endurece)

    def label(self) -> str:
        return self.url or (self.command.split()[0] if self.command else "?")


@dataclass
class HookResult:
    block: bool = False
    message: str = ""
    warnings: list[str] = field(default_factory=list)


class HookError(ValueError):
    pass


MODES = ("sync", "async")
_LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")


def mcp_tool_name(server: str, tool: str) -> str:
    """El mismo nombre con el que el agente ve la herramienta (code/mcp_project.py)."""
    return f"mcp__{server}__{re.sub(r'[^A-Za-z0-9_-]', '_', tool)}"[:64]


def endpoint_is_local(url: str) -> bool:
    from urllib.parse import urlsplit
    try:
        u = urlsplit(url)
    except ValueError:
        return False
    return u.scheme in ("http", "https") and (u.hostname or "") in _LOCAL_HOSTS and not u.username and not u.password


def validate(h: dict, endpoints=None) -> Hook:
    if not isinstance(h, dict):
        raise HookError("cada gancho debe ser un objeto")
    ev = h.get("event")
    if ev not in EVENTS:
        raise HookError(f"evento no válido: {ev!r} (usa {', '.join(EVENTS)})")
    cmd = str(h.get("command") or "").strip()
    url = str(h.get("url") or "").strip()
    if not cmd and not url:
        raise HookError("falta el comando")
    if cmd and url:
        raise HookError("un gancho es un comando o un endpoint, no ambos")
    if url:
        if not endpoint_is_local(url):
            raise HookError("el endpoint debe ser local (127.0.0.1, localhost o [::1])")
        if url not in set(endpoints or ()):
            raise HookError("endpoint no declarado en «endpoints»")
    else:
        from app.execution.commands import assess_command, parse_command
        from app.execution.tools import ToolError
        try:
            argv = parse_command(cmd)
        except ToolError as exc:
            raise HookError(str(exc)) from exc
        if (v := assess_command(argv))["blocked"]:
            raise HookError("comando bloqueado: " + "; ".join(v["blocked"]))
    try:
        to = float(h.get("timeout", DEFAULT_TIMEOUT))
    except (TypeError, ValueError) as exc:
        raise HookError("timeout debe ser un número") from exc
    mode = str(h.get("mode") or "sync")
    if mode not in MODES:
        raise HookError(f"modo no válido: {mode!r} (usa sync o async)")
    if mode == "async" and ev in NON_TOOL_EVENTS:
        raise HookError(f"un gancho de «{ev}» no puede ser asíncrono")
    security = h.get("security", False)
    if not isinstance(security, bool):
        raise HookError("security debe ser true o false")
    if security and mode == "async":
        raise HookError("un gancho de seguridad no puede ser asíncrono (no podría bloquear)")
    when_raw = h.get("if", h.get("when"))
    try:
        when = validate_if(when_raw)
    except ValueError as exc:
        raise HookError(str(exc)) from exc
    if when and ev in NON_TOOL_EVENTS:
        raise HookError(f"un gancho de «{ev}» no se asocia a una herramienta: no admite `if`")
    on_failure = str(h.get("on_failure", h.get("onFailure", "warn")))
    if on_failure not in ON_FAILURE:
        raise HookError(f"on_failure no válido: {on_failure!r} (usa warn o block)")
    if on_failure == "block" and mode == "async":
        raise HookError("un gancho asíncrono no puede bloquear: on_failure=block exige modo sync")
    mcp = None
    if h.get("mcp") is not None:
        m = h.get("mcp")
        if not isinstance(m, dict) or not str(m.get("server") or "").strip() or not str(m.get("tool") or "").strip():
            raise HookError("mcp debe ser {\"server\": …, \"tool\": …}")
        if ev in NON_TOOL_EVENTS:
            raise HookError(f"un gancho de «{ev}» no se asocia a una herramienta")
        mcp = {"server": str(m["server"]).strip()[:80], "tool": str(m["tool"]).strip()[:80]}
    return Hook(ev, cmd, str(h.get("match") or "*")[:200], max(0.5, min(to, MAX_TIMEOUT)), (str(h["project"]) if h.get("project") else None),
                mode, mcp, url, security, when, on_failure)


class HookStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.error: str | None = None
        self.endpoints: list[str] = []

    def load(self) -> list[Hook]:
        self.error = None
        self.endpoints = []
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as exc:
            self.error = f"hooks.json ilegible: {exc}"          # no se ignora en silencio: se muestra
            return []
        items = raw.get("hooks") if isinstance(raw, dict) else None
        if not isinstance(items, list):
            self.error = "hooks.json debe tener la forma {\"hooks\": [...]}"
            return []
        eps = raw.get("endpoints") if isinstance(raw.get("endpoints"), list) else []
        self.endpoints = [str(e) for e in eps if isinstance(e, str) and endpoint_is_local(e)][:MAX_HOOKS]
        out = []
        for i, h in enumerate(items[:MAX_HOOKS]):
            try:
                out.append(validate(h, self.endpoints))
            except HookError as exc:
                self.error = f"gancho {i + 1} descartado: {exc}"
        if len(items) > MAX_HOOKS:
            self.error = f"solo se leen los primeros {MAX_HOOKS} ganchos"
        return out

    def save(self, hooks: list[dict], endpoints: list[str] | None = None) -> list[Hook]:
        if len(hooks) > MAX_HOOKS:
            raise HookError(f"máximo {MAX_HOOKS} ganchos")
        if endpoints is None:                                     # sin «endpoints» en la petición se conservan los declarados
            self.load()
            endpoints = list(self.endpoints)
        if not isinstance(endpoints, list) or len(endpoints) > MAX_HOOKS:
            raise HookError("endpoints debe ser una lista corta")
        endpoints = [str(e).strip() for e in endpoints if str(e).strip()]
        for e in endpoints:
            if not endpoint_is_local(e):
                raise HookError("el endpoint debe ser local (127.0.0.1, localhost o [::1])")
        valid = [validate(h, endpoints) for h in hooks]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        from app.platform_support.fsutil import atomic_write_text as _awt  # CORE-04
        data = {"hooks": [asdict(h) for h in valid]}
        if endpoints:
            data["endpoints"] = endpoints
        _awt(self.path, json.dumps(data, ensure_ascii=False, indent=2))
        self.endpoints = endpoints
        return valid


def _clip(v, n=2000):
    if isinstance(v, str):
        return v if len(v) <= n else v[:n] + "…"
    if isinstance(v, dict):
        return {k: _clip(x, n) for k, x in list(v.items())[:30]}
    if isinstance(v, list):
        return [_clip(x, n) for x in v[:30]]
    return v


def _post_local(url: str, data: bytes, timeout: float) -> tuple[int | None, str]:
    """POST a un endpoint local declarado. Sin redirecciones (no puede rebotar fuera) ni proxy (es loopback)."""
    import urllib.error
    import urllib.request

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
    req = urllib.request.Request(url, data=data, method="POST", headers={"Content-Type": "application/json"})
    try:
        with opener.open(req, timeout=timeout) as r:                    # noqa: S310 — loopback validado en validate()
            body = r.read(8192).decode("utf-8", "replace")
            status = r.status
    except urllib.error.HTTPError as exc:
        return exc.code, ""
    if not 200 <= status < 300:
        return status, ""
    try:
        d = json.loads(body or "{}")
    except ValueError:
        return 0, ""
    if isinstance(d, dict) and d.get("decision") == "block":
        return BLOCK_CODE, str(d.get("message") or "")[:1500]
    return 0, str(d.get("message") or "")[:1500] if isinstance(d, dict) else ""


class HookRunner:
    def __init__(self, hooks: list[Hook], cwd, runner=None, project_key: str | None = None, http=None, on_async=None):
        self.cwd = cwd
        if runner is None:
            from app.execution.commands import run_argv
            runner = run_argv
        self.runner = runner
        self.http = http or _post_local
        self.on_async = on_async                     # NEW-66: callback(evento) para el resultado de los ganchos asíncronos
        from app.core import safe_mode as _safe                      # CC-30: modo seguro/mínimo = ningún gancho de usuario
        self.hooks = [] if _safe.blocks("hooks") else [h for h in hooks if h.project is None or (project_key is not None and h.project == project_key)]
        self.stop_used = False
        self.cancel_flag = None                      # NEW-66: CancelFlag de la tarea (lo pone AgentLoop)
        self._pending: set[asyncio.Task] = set()

    def _for(self, event: str, tool: str = "", args: dict | None = None) -> list[Hook]:
        out = []
        for h in self.hooks:
            if h.event != event:
                continue
            if event not in NON_TOOL_EVENTS:
                if h.mcp:                                                # NEW-66: exactamente esa herramienta MCP
                    if tool != mcp_tool_name(h.mcp["server"], h.mcp["tool"]):
                        continue
                elif not any(fnmatch.fnmatch(tool, g.strip()) for g in h.match.split("|") if g.strip()):
                    continue
                if h.when and not if_matches(h.when, tool, args):          # CC-02: filtro `if` por regla
                    continue
            out.append(h)
        return out

    async def _exec(self, h: Hook, payload: dict) -> tuple[int | None, str, bool, str | None]:
        try:
            data = json.dumps(payload, ensure_ascii=False, default=str).encode()
            if h.url:
                try:
                    code, out = await asyncio.wait_for(asyncio.to_thread(self.http, h.url, data, h.timeout), h.timeout + 0.5)
                except asyncio.TimeoutError:
                    return None, "", True, None
                return code, out, False, None
            from app.execution.commands import parse_command
            argv = parse_command(h.command)
            code, out, timed = await self.runner(argv, self.cwd, h.timeout, data)
            return code, out, timed, None
        except Exception as exc:                                       # noqa: BLE001 — programa ausente, sin aislamiento…
            return None, "", False, f"{type(exc).__name__}: {str(exc)[:160]}"

    def _emit_async(self, ev: dict) -> None:
        if self.on_async is None:
            return
        try:
            self.on_async(ev)
        except Exception:                                              # noqa: BLE001 — avisar nunca rompe la tarea
            log.debug("hook_async: no se pudo emitir", exc_info=True)

    async def _run_async(self, h: Hook, payload: dict) -> None:
        label = h.label()
        try:
            coro = asyncio.wait_for(self._exec(h, payload), h.timeout + 1.0)
            if self.cancel_flag is not None:
                from app.agent.loop_support import cancellable
                coro = cancellable(coro, self.cancel_flag)
            code, out, timed, err = await coro
        except asyncio.TimeoutError:
            code, out, timed, err = None, "", True, None
        except Exception as exc:                                       # noqa: BLE001 — Cancelled de la tarea
            if type(exc).__name__ == "Cancelled":
                self._emit_async({"type": "hook_async", "hook": label, "tool": payload.get("tool", ""), "status": "cancelled"})
                return
            code, out, timed, err = None, "", False, f"{type(exc).__name__}: {str(exc)[:160]}"
        except asyncio.CancelledError:
            self._emit_async({"type": "hook_async", "hook": label, "tool": payload.get("tool", ""), "status": "cancelled"})
            raise
        if err:
            st, msg = "error", f"no pudo ejecutarse ({err})"
        elif timed:
            st, msg = "timeout", f"superó {h.timeout:g} s y se detuvo"
        elif code == 0:
            st, msg = "ok", ""
        else:
            st, msg = "warning", (f"terminó con código {code}" + (" (asíncrono: no bloquea)" if code == BLOCK_CODE else ""))
        from app.security.external_content import wrap_external
        self._emit_async({"type": "hook_async", "hook": label, "tool": payload.get("tool", ""), "status": st, "text": msg,
                          "output": wrap_external(out.strip()[-1500:], "gancho") if (out or "").strip() else ""})

    def cancel_async(self) -> int:
        """Cancela los ganchos asíncronos aún en marcha (al cancelar la tarea). Devuelve cuántos."""
        n = 0
        for t in list(self._pending):
            if not t.done():
                t.cancel()
                n += 1
        return n

    @property
    def pending_async(self) -> int:
        return sum(1 for t in self._pending if not t.done())

    async def run(self, event: str, tool: str = "", args: dict | None = None, extra: dict | None = None) -> HookResult:
        res = HookResult()
        payload = {"event": event, "tool": tool, "args": _clip(copy.deepcopy(args or {})), "cwd": str(self.cwd),
                   **copy.deepcopy(extra or {})}
        for h in self._for(event, tool, args):
            label = h.label()
            if h.mode == "async":
                try:
                    t = asyncio.get_running_loop().create_task(self._run_async(h, copy.deepcopy(payload)))
                except RuntimeError:
                    res.warnings.append(f"el gancho «{label}» es asíncrono y no hay bucle: no se ejecutó")
                    continue
                self._pending.add(t)
                t.add_done_callback(self._pending.discard)
                continue
            code, out, timed, err = await self._exec(h, payload)
            if (err or timed) and (h.security or h.on_failure == "block"):   # AND-77/CC-02: falla cerrado (sin filtrar el error al modelo)
                res.block = True
                _t = "de seguridad " if h.security else ""
                res.message = (f"el gancho {_t}«{label}» no pudo ejecutarse: bloqueado por precaución" if err else
                               f"el gancho {_t}«{label}» superó {h.timeout:g} s: bloqueado por precaución")
                return res
            if err:
                res.warnings.append(f"el gancho «{label}» no pudo ejecutarse ({err})")
            elif timed:
                res.warnings.append(f"el gancho «{label}» superó {h.timeout:g} s y se detuvo (no bloquea)")
            elif code == BLOCK_CODE:
                res.block = True
                res.message = (out or "").strip()[-1500:] or f"el gancho «{label}» lo bloqueó"
                return res
            elif code not in (0, None) and h.on_failure == "block":     # CC-02: onFailure=block endurece también otros códigos de error
                res.block = True
                res.message = f"el gancho «{label}» falló (código {code}) y está configurado para bloquear"
                return res
            elif code not in (0, None):
                res.warnings.append(f"el gancho «{label}» terminó con código {code} (no bloquea)")
        return res
