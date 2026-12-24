"""core/hooks.py — motor de hooks INTERNO (P9; P67 lo amplía con autoridad acotada).

Eventos: session_start · pre_prompt · pre_tool · post_tool · post_turn · session_end.
Un hook recibe {event, tool, args, result, origin} y devuelve {action: allow|deny|modify|ask, reason, patch}.

  · Orden determinista: prioridad ascendente y, a igualdad, orden de registro.
  · Un `deny` corta la cadena. `modify` aplica `patch` (fusión superficial) a los argumentos y SIGUE: el pipeline de
    permisos corre DESPUÉS con los argumentos ya modificados (un hook nunca esquiva la comprobación). `ask` fuerza
    confirmación humana aunque la política dijera «permitir».
  · Si un hook falla o se pasa de tiempo: los de tipo `security` → deny; los de `telemetry` → allow con aviso.
  · Hooks de PLUGIN (command/http) detrás de `andromeda_plugin_hooks` (apagado): 5 s, entorno sin secretos, y solo
    pueden restringir (deny/ask), nunca `modify` ni conceder.
  · Cada ejecución queda en el tracer con su duración (`trace`).
  · N4-006: los callbacks síncronos corren en un ejecutor ACOTADO bajo el mismo `timeout` que los asíncronos (no bloquean el
    bucle). Un hilo no se puede matar: tras un timeout el hilo puede seguir vivo hasta que el callback vuelva; su resultado
    se descarta y el hook `security` deniega. Un plugin NO confiable necesitaría un proceso terminable (no es este motor).
  · N4-007: cada hook recibe una COPIA PROFUNDA de args/result; solo `patch` (copiado y validado) cambia los argumentos.
Los ganchos de USUARIO (comandos, `agent/hooks.py`) siguen igual: corren tras la política, solo pueden restringir.
AND-77 · CONTRATO ÚNICO con `agent/hooks.py` (tabla completa en su docstring): mismo significado de permitir/bloquear/aviso, mismo
fallo cerrado para `security` (aquí `kind="security"`, allí `"security": true`) y aviso para el resto. `modify` solo en `pre_tool`
(tras él corre el pipeline de permisos); en `post_tool` un `modify` NO puede cambiar el resultado ya producido (solo existe `patch`
sobre argumentos de una llamada futura, que en post_tool ya no se ejecuta). Equivalencias: `stop` de usuario ≈ `post_turn` aquí.
"""
from __future__ import annotations

import asyncio
import contextvars
import copy
import inspect
import json
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from app.platform_support.pools import RuntimeExecutor
from app.core.hook_events import NEW_EVENTS, ON_FAILURE, if_matches, validate_if   # CC-02 (módulo sin dependencias del motor)

EVENTS = ("session_start", "pre_prompt", "pre_tool", "post_tool", "post_turn", "session_end") + NEW_EVENTS
ACTIONS = ("allow", "deny", "modify", "ask")
KINDS = ("security", "telemetry", "plugin")
DEFAULT_TIMEOUT = 5.0

HookFn = Callable[[dict], "dict | Awaitable[dict]"]
_POOL = RuntimeExecutor(workers=4, name="andromeda-hook")   # N4-006: acotado; no crece sin límite


def close_pool() -> None:
    _POOL.shutdown(wait=False, cancel_futures=True)


async def _invocar(h: "HookSpec", payload: dict):
    """Ejecuta el hook bajo `h.timeout` (total), sea síncrono o asíncrono, sin bloquear el bucle de eventos."""
    loop = asyncio.get_running_loop()
    limite = loop.time() + h.timeout
    if inspect.iscoroutinefunction(h.fn):
        r = h.fn(payload)
    else:
        ctx = contextvars.copy_context()
        r = await asyncio.wait_for(loop.run_in_executor(_POOL, ctx.run, h.fn, payload), timeout=h.timeout)
    if inspect.isawaitable(r):
        r = await asyncio.wait_for(r, timeout=max(limite - loop.time(), 0.001))
    return r


@dataclass
class HookSpec:
    name: str
    event: str
    fn: HookFn
    kind: str = "telemetry"
    priority: int = 100
    timeout: float = DEFAULT_TIMEOUT
    order: int = 0
    tools: frozenset = frozenset()       # NEW-66: vacío = todas; si no, solo esas (p. ej. «mcp__srv__tool»)
    when: str = ""                       # CC-02: filtro `if` con sintaxis de regla («run_command(git *)», «fetch_url(@url=*.io)»)
    on_failure: str = "warn"             # CC-02: «warn» (aviso) | «deny» (bloquea si el hook falla). `security`/`plugin` siempre deny


@dataclass
class HookOutcome:
    action: str = "allow"
    reason: str = ""
    args: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    trace: list[dict] = field(default_factory=list)


class HookEngine:
    def __init__(self):
        self._hooks: list[HookSpec] = []
        self._lock = threading.Lock()
        self._n = 0

    def register(self, name: str, event: str, fn: HookFn, *, kind: str = "telemetry", priority: int = 100,
                 timeout: float = DEFAULT_TIMEOUT, tools=None, when: str = "", on_failure: str = "warn") -> HookSpec:
        if event not in EVENTS:
            raise ValueError(f"evento desconocido: {event}")
        if kind not in KINDS:
            raise ValueError(f"tipo de hook desconocido: {kind}")
        when = validate_if(when)
        if on_failure == "block":
            on_failure = "deny"
        if on_failure not in ("warn", "deny"):
            raise ValueError(f"on_failure desconocido: {on_failure} (warn|deny)")
        if kind == "plugin":
            from app.core import safe_mode as _safe                  # CC-30
            if _safe.blocks("plugins"):
                raise PermissionError("los hooks de plugins están desactivados por el modo seguro")
            from app.platform_support.flags import get_flag
            try:
                from app.config import settings
                activo = get_flag(settings, "andromeda_plugin_hooks")
            except Exception:                             # noqa: BLE001
                activo = False
            if not activo:
                raise PermissionError("los hooks de plugins están desactivados (andromeda_plugin_hooks)")
            timeout = min(timeout, DEFAULT_TIMEOUT)
        with self._lock:
            self._n += 1
            h = HookSpec(name, event, fn, kind, priority, timeout, self._n, frozenset(tools or ()), when, on_failure)
            self._hooks = [x for x in self._hooks if x.name != name] + [h]
        return h

    def unregister(self, name: str) -> None:
        with self._lock:
            self._hooks = [h for h in self._hooks if h.name != name]

    def hooks_for(self, event: str, disabled=()) -> list[HookSpec]:
        """`disabled`: nombres de hooks de instalaciones desactivadas para el proyecto (`install_manifest.disabled_for(p)["ids"]["hook"]`)."""
        with self._lock:
            return sorted((h for h in self._hooks if h.event == event and h.name not in disabled), key=lambda h: (h.priority, h.order))

    async def run(self, event: str, *, tool: str = "", args: dict | None = None, result=None, origin: str = "", disabled=()) -> HookOutcome:
        out = HookOutcome(args=copy.deepcopy(dict(args or {})))
        for h in self.hooks_for(event, disabled):
            if h.tools and tool not in h.tools:            # NEW-66: hook asociado a herramientas concretas (también MCP)
                continue
            if h.when and not if_matches(h.when, tool, out.args):      # CC-02: filtro `if` por regla
                continue
            t0 = time.perf_counter()
            try:
                # N4-007: copia profunda por hook; si no se puede aislar, el hook falla (security → deny), no se comparte
                payload = {"event": event, "tool": tool, "args": copy.deepcopy(out.args), "result": copy.deepcopy(result),
                           "origin": origin}
                r = await _invocar(h, payload)
                r = r or {}
                accion = r.get("action", "allow")
                if accion not in ACTIONS:
                    raise ValueError(f"acción no válida: {accion}")
                patch = None
                if accion == "modify" and h.kind != "plugin":
                    patch = r.get("patch") or {}
                    if not isinstance(patch, dict) or not all(isinstance(k, str) for k in patch):
                        raise ValueError("patch no válido: debe ser un objeto con claves de texto")
                    patch = copy.deepcopy(patch)           # el hook no conserva referencias a lo que se aplica
            except Exception as exc:                      # noqa: BLE001 — fallo/tiempo: depende del tipo
                es_tiempo = isinstance(exc, asyncio.TimeoutError)
                motivo = f"hook «{h.name}» {'superó el tiempo' if es_tiempo else 'falló'}: {str(exc)[:120]}"
                if h.kind in ("security", "plugin") or h.on_failure == "deny":
                    accion, r = "deny", {"reason": motivo}
                else:
                    accion, r = "allow", {}
                    out.warnings.append(motivo)
            ms = round((time.perf_counter() - t0) * 1000, 2)
            out.trace.append({"hook": h.name, "event": event, "kind": h.kind, "action": accion, "ms": ms})
            _traza(h, event, accion, ms)
            if accion == "modify" and event != "pre_tool" and event in NEW_EVENTS:   # CC-02: en eventos nuevos solo se restringe
                out.warnings.append(f"hook «{h.name}» intentó modificar en «{event}»: ignorado (solo pre_tool admite modify)")
                continue
            if accion == "modify":
                if h.kind == "plugin":                    # un plugin solo puede restringir
                    out.warnings.append(f"hook de plugin «{h.name}» intentó modificar argumentos: ignorado")
                    continue
                out.args.update(patch or {})
                out.reason = r.get("reason", out.reason)
                continue
            if accion == "ask":
                out.action, out.reason = "ask", r.get("reason") or f"«{h.name}» pide confirmación"
                continue
            if accion == "deny":
                out.action, out.reason = "deny", r.get("reason") or f"bloqueado por «{h.name}»"
                return out
        return out


def _traza(h: HookSpec, event: str, accion: str, ms: float) -> None:
    try:
        from app.observability import diagnostics as diag
        diag.log("hooks", f"{event} · {h.name} → {accion}", data={"tipo": h.kind}, duration_ms=ms,
                 level="warn" if accion != "allow" else "info")
    except Exception:                                     # noqa: BLE001 — registrar nunca rompe
        pass


# ── hooks integrados ───────────────────────────────────────────────────────────────────────────────
_SECRETO = re.compile(r"(sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----|"
                      r"xox[baprs]-[A-Za-z0-9-]{10,})")
_SALIDA = {"write_file", "edit_file", "apply_patch", "append_file", "web_search", "fetch_url", "run_command", "memory_write", "memory_create",
           "memory_replace", "create_document", "edit_document"}
_TOKENS: dict[str, int] = {"llamadas": 0, "chars_resultado": 0}


def _no_secretos_en_salida(p: dict) -> dict:
    """security: un secreto no se escribe en archivos, memoria ni sale por la red, lo haya puesto quien lo haya puesto."""
    if p["tool"] in _SALIDA and _SECRETO.search(json.dumps(p["args"], ensure_ascii=False, default=str)):
        return {"action": "deny", "reason": "los argumentos contienen lo que parece una clave o un secreto"}
    return {"action": "allow"}


def _contador(p: dict) -> dict:
    """telemetry: llamadas y tamaño de resultados (contador del proceso)."""
    if p["event"] == "pre_tool":
        _TOKENS["llamadas"] += 1
    elif p["event"] == "post_tool":
        _TOKENS["chars_resultado"] += len(str(p.get("result") or ""))
    return {"action": "allow"}


ENGINE = HookEngine()
ENGINE.register("no-secretos-en-salida", "pre_tool", _no_secretos_en_salida, kind="security", priority=10)
ENGINE.register("contador", "pre_tool", _contador, kind="telemetry", priority=900)
ENGINE.register("contador-post", "post_tool", _contador, kind="telemetry", priority=900)


def counters() -> dict:
    return dict(_TOKENS)
