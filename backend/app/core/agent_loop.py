"""core/agent_loop.py — piezas comunes del bucle de agente (P4, con las enmiendas de §8.5).

En la 1.2 hay dos bucles reales: el del agente (`agent/loop.py`: rondas, presupuestos, detector de repetición,
compactación con marcador, prefijo estable) y el de herramientas del chat (`mcp/executor.py`: rondas con `<tool_call>`).
Este módulo les da lo que les faltaba en común, sin cambiar la API pública:

  · estados explícitos `Requesting → ToolReview → ToolRunning → Compacting → Done/Stopped`;
  · `DenialCounter`: 3 denegaciones seguidas o 20 por sesión → se detiene y se pregunta al usuario;
  · `Limits` (iteraciones, tokens, segundos) y un `run_loop` mínimo y probado con un modelo simulado, que sirve de
    referencia de contrato: resultado de herramienta SIEMPRE al final (prefijo estable), error de herramienta devuelto al
    modelo para que reintente, y eventos estructurados por iteración.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Awaitable, Callable


class LoopState(str, Enum):
    REQUESTING = "requesting"
    TOOL_REVIEW = "tool_review"
    TOOL_RUNNING = "tool_running"
    COMPACTING = "compacting"
    DONE = "done"
    STOPPED = "stopped"


@dataclass
class Limits:
    max_iter: int = 4
    max_tokens: int | None = None
    max_seconds: float | None = None


class DenialCounter:
    """3 denegaciones SEGUIDAS o 20 en total por sesión → parar y preguntar (§8.5 R-enmienda de P4/P49)."""

    def __init__(self, consecutive: int = 3, total: int = 20):
        self.max_consecutive, self.max_total = consecutive, total
        self.consecutive = 0
        self.total = 0

    def deny(self) -> None:
        self.consecutive += 1
        self.total += 1

    def ok(self) -> None:
        self.consecutive = 0

    @property
    def stop(self) -> str | None:
        if self.consecutive >= self.max_consecutive:
            return f"{self.consecutive} acciones denegadas seguidas"
        if self.total >= self.max_total:
            return f"{self.total} acciones denegadas en esta sesión"
        return None


@dataclass
class LoopResult:
    text: str
    state: LoopState
    iterations: int
    stop_reason: str | None = None
    events: list[dict] = field(default_factory=list)
    messages: list[dict] = field(default_factory=list)


ModelFn = Callable[[list[dict]], Awaitable[dict]]          # → {"content": str, "tool_calls": [{"name", "args"}], "tokens": int}
ToolFn = Callable[[str, dict], Awaitable[str]]
GuardFn = Callable[[str, dict], Awaitable[tuple[bool, str]]]


async def run_loop(messages: list[dict], model: ModelFn, tool: ToolFn, *, limits: Limits | None = None,
                   guard: GuardFn | None = None, result_max_chars: int = 8000, on_event=None,
                   clock: Callable[[], float] = time.monotonic) -> LoopResult:
    lim = limits or Limits()
    msgs = list(messages)
    events: list[dict] = []
    denials = DenialCounter()
    tokens = 0
    t0 = clock()
    retried: set[str] = set()

    def emit(**ev):
        events.append(ev)
        if on_event:
            on_event(ev)

    for it in range(1, lim.max_iter + 1):
        if lim.max_seconds and clock() - t0 >= lim.max_seconds:
            return LoopResult(_resumen(msgs, "tiempo"), LoopState.STOPPED, it - 1, "time", events, msgs)
        if lim.max_tokens and tokens >= lim.max_tokens:
            return LoopResult(_resumen(msgs, "tokens"), LoopState.STOPPED, it - 1, "tokens", events, msgs)
        emit(type="state", state=LoopState.REQUESTING.value, iteration=it)
        reply = await model(msgs)
        tokens += int(reply.get("tokens") or 0)
        calls = reply.get("tool_calls") or []
        emit(type="model", iteration=it, calls=len(calls), tokens=reply.get("tokens"))
        if not calls:
            emit(type="state", state=LoopState.DONE.value, iteration=it)
            return LoopResult(reply.get("content", ""), LoopState.DONE, it, None, events, msgs)
        msgs.append({"role": "assistant", "content": reply.get("content", ""), "tool_calls": calls})
        for c in calls:
            emit(type="state", state=LoopState.TOOL_REVIEW.value, tool=c["name"])
            if guard is not None:
                ok, motivo = await guard(c["name"], c.get("args") or {})
                if not ok:
                    denials.deny()
                    msgs.append({"role": "tool", "name": c["name"],
                                 "content": f"Acción bloqueada: {motivo}. Busca una vía más segura; no intentes esquivar el bloqueo."})
                    emit(type="denied", tool=c["name"], reason=motivo)
                    if denials.stop:
                        emit(type="state", state=LoopState.STOPPED.value, reason=denials.stop)
                        return LoopResult(f"Me detuve: {denials.stop}. ¿Cómo quieres seguir?", LoopState.STOPPED, it,
                                          "denials", events, msgs)
                    continue
                denials.ok()
            emit(type="state", state=LoopState.TOOL_RUNNING.value, tool=c["name"])
            t1 = clock()
            try:
                out = await tool(c["name"], c.get("args") or {})
                ok = True
            except Exception as exc:  # noqa: BLE001 — el error vuelve al modelo (una vez) para que lo corrija
                out = f"ERROR: {exc}"
                ok = False
                if c["name"] in retried:
                    out += " (ya falló antes: no la repitas igual)"
                retried.add(c["name"])
            if len(out) > result_max_chars:
                out = out[:result_max_chars] + f"\n[… recortado: {len(out)} caracteres]"
            msgs.append({"role": "tool", "name": c["name"], "content": out})      # SIEMPRE al final: prefijo estable
            emit(type="tool", tool=c["name"], ok=ok, ms=round((clock() - t1) * 1000, 1))
    return LoopResult(_resumen(msgs, "iteraciones"), LoopState.STOPPED, lim.max_iter, "iterations", events, msgs)


def _resumen(msgs: list[dict], motivo: str) -> str:
    hechas = [m["name"] for m in msgs if m.get("role") == "tool"]
    return (f"Me detuve por el límite de {motivo}. Herramientas usadas: {', '.join(hechas[-8:]) or 'ninguna'}. "
            "¿Quieres que continúe?")
