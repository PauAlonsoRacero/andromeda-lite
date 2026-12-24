"""core/hook_events.py — CC-02: mapa de eventos frente a Claude Code, filtro `if` por regla y puerta de eventos nuevos.

Un solo contrato para los dos motores de hooks (core/hooks.py internos · agent/hooks.py de usuario):
  · un hook SOLO restringe (deny/ask/bloquear); ninguno concede ni amplía permisos;
  · `security` falla CERRADO (error o plazo = bloqueo); `onFailure: "block"|"deny"` permite endurecer también a los demás;
  · sin hooks LLM (prompt/agente) en controles obligatorios;
  · el filtro `if` usa la sintaxis de reglas: `Tool`, `Tool(patrón)` (patrón sobre ruta/comando/URL) o `Tool(@param=glob)`.
Eventos nuevos (mismo contrato; solo restringen):
  pre_compact · model_change · subagent_start · permission_request · config_change
Aquí SOLO hay datos y la puerta `gate`; el motor no depende de este módulo salvo por `NEW_EVENTS` y `if_matches`.
"""
from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field

NEW_EVENTS = ("pre_compact", "model_change", "subagent_start", "permission_request", "config_change")
# eventos nuevos sin herramienta asociada (el filtro `match`/`mcp`/`if` no aplica en el motor de usuario)
NEW_NON_TOOL = ("pre_compact", "model_change", "subagent_start", "config_change")
ON_FAILURE = ("warn", "block")

_IF_RE = re.compile(r"^\s*([\w*?\[\]|.-]+)\s*(?:\((.*)\))?\s*$", re.S)
_CMD_KEYS = ("command", "url", "query", "name")
_PATH_KEYS = ("path", "src", "dst")

# Mapa de eventos de Claude Code frente a Andromeda. estado: igual · equivalente · añadido (CC-02) · no_aplica · pendiente
EVENT_MAP = (
    {"claude_code": "SessionStart", "interno": "session_start", "usuario": "session_start", "estado": "igual"},
    {"claude_code": "UserPromptSubmit", "interno": "pre_prompt", "usuario": None, "estado": "equivalente (solo interno)"},
    {"claude_code": "PreToolUse", "interno": "pre_tool", "usuario": "pre_tool", "estado": "igual"},
    {"claude_code": "PostToolUse", "interno": "post_tool", "usuario": "post_tool", "estado": "igual"},
    {"claude_code": "Stop", "interno": "post_turn", "usuario": "stop", "estado": "equivalente"},
    {"claude_code": "SessionEnd", "interno": "session_end", "usuario": None, "estado": "equivalente (solo interno)"},
    {"claude_code": "PreCompact", "interno": "pre_compact", "usuario": "pre_compact", "estado": "añadido (CC-02): puede bloquear con motivo"},
    {"claude_code": "(cambio de modelo)", "interno": "model_change", "usuario": "model_change", "estado": "añadido (CC-02)"},
    {"claude_code": "SubagentStart", "interno": "subagent_start", "usuario": "subagent_start", "estado": "añadido (CC-02)"},
    {"claude_code": "PermissionRequest", "interno": "permission_request", "usuario": "permission_request",
     "estado": "añadido (CC-02): solo puede endurecer; nunca aprueba"},
    {"claude_code": "ConfigChange", "interno": "config_change", "usuario": "config_change", "estado": "añadido (CC-02)"},
    {"claude_code": "PermissionDenied", "interno": None, "usuario": None, "estado": "pendiente (sin valor: ya se registra la denegación)"},
    {"claude_code": "SubagentStop / TaskCreated / TaskCompleted", "interno": None, "usuario": None, "estado": "pendiente (CC-05/CC-10)"},
    {"claude_code": "CwdChanged / FileChanged / WorktreeCreate", "interno": None, "usuario": None, "estado": "no aplica en Lite"},
    {"claude_code": "Elicitation", "interno": None, "usuario": None, "estado": "no aplica en Lite"},
    {"claude_code": "manejadores prompt/agente", "interno": None, "usuario": None,
     "estado": "rechazado a propósito: sin hooks con modelo en controles obligatorios"},
)


def parse_if(rule: str):
    """'run_command(git *)' → ('run_command', 'git *'); 'edit_file' → ('edit_file', None). ValueError si la sintaxis no vale."""
    m = _IF_RE.match(rule or "")
    if not m:
        raise ValueError(f"filtro `if` no válido: {rule!r} (usa Herramienta, Herramienta(patrón) o Herramienta(@param=glob))")
    return m.group(1), (m.group(2).strip() if m.group(2) is not None else None)


def _strs(v):
    if isinstance(v, str):
        yield v
    elif isinstance(v, (list, tuple)):
        for x in v:
            yield from _strs(x)


def if_matches(rule: str, tool: str, args: dict | None) -> bool:
    """¿Cumple la llamada el filtro `if`? Regla vacía = siempre. Sintaxis inválida = NO coincide (un filtro roto no abre nada:
    el hook sigue sin ejecutarse; para `security` valida() ya lo rechaza al cargar)."""
    if not rule:
        return True
    try:
        tool_glob, pat = parse_if(rule)
    except ValueError:
        return False
    if not any(fnmatch.fnmatch(tool, g.strip()) for g in tool_glob.split("|") if g.strip()):
        return False
    if pat in (None, "", "*"):
        return True
    args = args or {}
    if pat.startswith("@"):
        k, sep, g = pat[1:].partition("=")
        if not sep or k.strip() not in args:
            return False
        return any(fnmatch.fnmatch(s, g.strip()) for s in _strs(args[k.strip()]))
    cands = [s.replace("\\", "/") for k in _PATH_KEYS + _CMD_KEYS for s in _strs(args.get(k))]
    return any(fnmatch.fnmatch(c, pat) for c in cands)


def validate_if(rule) -> str:
    if rule in (None, ""):
        return ""
    if not isinstance(rule, str) or len(rule) > 200:
        raise ValueError("`if` debe ser un texto corto")
    parse_if(rule)
    return rule.strip()


@dataclass
class GateResult:
    allowed: bool = True
    reason: str = ""
    warnings: list = field(default_factory=list)


async def gate(event: str, user_hooks=None, *, tool: str = "", args: dict | None = None, extra: dict | None = None) -> GateResult:
    """Puerta de un evento NUEVO: ejecuta los hooks internos y los de usuario. Solo puede BLOQUEAR (deny, `ask` sin interfaz = bloqueo,
    gancho de usuario con código 2). Un fallo del propio motor interno NO bloquea la acción (la política ya decidió); el de un hook
    `security` sí (lo resuelve el motor). Devuelve allowed=False + motivo."""
    res = GateResult()
    try:
        from app.core.hooks import ENGINE
        o = await ENGINE.run(event, tool=tool, args=dict(args or {}), result=extra)
        res.warnings += list(o.warnings)
        if o.action in ("deny", "ask"):            # sin interfaz de aprobación en esta puerta: pedir confirmación = no seguir
            return GateResult(False, o.reason or f"bloqueado por un hook de «{event}»", res.warnings)
    except Exception as exc:                       # noqa: BLE001 — el registro nunca rompe; la política ya corrió
        res.warnings.append(f"hooks internos de «{event}»: {type(exc).__name__}")
    if user_hooks is not None:
        try:
            r = await user_hooks.run(event, tool, args, extra)
            res.warnings += list(r.warnings)
            if r.block:
                return GateResult(False, r.message or f"bloqueado por un gancho de «{event}»", res.warnings)
        except Exception as exc:                   # noqa: BLE001
            res.warnings.append(f"ganchos de usuario de «{event}»: {type(exc).__name__}")
    return res


def overview(user_hooks=None, user_error: str | None = None, endpoints=None) -> dict:
    """Vista de SOLO LECTURA de `/hooks`: mapa de eventos, hooks internos registrados y hooks de usuario cargados."""
    from app.core import hooks as ch
    internos = [{"name": h.name, "event": h.event, "kind": h.kind, "priority": h.priority, "timeout": h.timeout,
                 "tools": sorted(h.tools), "if": h.when, "on_failure": h.on_failure}
                for ev in ch.EVENTS for h in ch.ENGINE.hooks_for(ev)]
    usuario = []
    for h in (user_hooks or []):
        usuario.append({"event": h.event, "label": h.label(), "match": h.match, "mcp": h.mcp, "if": getattr(h, "when", ""),
                        "mode": h.mode, "security": h.security, "on_failure": getattr(h, "on_failure", "warn"),
                        "timeout": h.timeout, "project": h.project})
    return {"read_only": True, "events": list(EVENT_MAP), "internal": internos, "user": usuario, "error": user_error,
            "endpoints": list(endpoints or []),
            "contract": ["un hook solo restringe: ninguno concede permisos", "security falla cerrado", "sin hooks con modelo en controles obligatorios"]}
