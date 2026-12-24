"""core/strategies.py — estrategias de bucle por nivel de potencia (P11), sobre core/agent_loop.run_loop.

  direct        una inferencia
  react         bucle con herramientas, máx. 3 iteraciones
  plan_execute  1.ª inferencia: plan JSON (≤ 5 pasos: objetivo, herramienta prevista, criterio de éxito) validado con
                esquema (`format`); cada paso con react acotado; si un paso falla, se replanifica UNA vez
  reflexion     tras un fallo VERIFICADO, el modelo escribe una lección (≤ 2 frases) que se guarda como memoria
                episódica con origen=inferido, y se reintenta una vez
El router elige según nivel y tipo de tarea; un ajuste permite forzarla. Trazas: estrategia, iteraciones, tokens, resultado.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from app.core.agent_loop import Limits, run_loop

PLAN_SCHEMA = {"type": "object", "properties": {"pasos": {"type": "array", "maxItems": 5, "items": {
    "type": "object", "properties": {"objetivo": {"type": "string"}, "herramienta": {"type": "string"},
                                     "criterio": {"type": "string"}}, "required": ["objetivo", "criterio"]}}},
    "required": ["pasos"]}
ESTRATEGIAS = ("direct", "react", "plan_execute", "reflexion")


def choose(level: str, task: str = "chat", forced: str | None = None) -> str:
    if forced in ESTRATEGIAS:
        return forced
    if level == "low":
        return "direct"
    if level == "mid":
        return "react"
    if task in ("code", "analysis") or level == "ultra":
        return "plan_execute"
    return "react"


def valid_plan(d) -> bool:
    if not isinstance(d, dict) or not isinstance(d.get("pasos"), list) or not (1 <= len(d["pasos"]) <= 5):
        return False
    return all(isinstance(p, dict) and isinstance(p.get("objetivo"), str) and isinstance(p.get("criterio"), str) for p in d["pasos"])


@dataclass
class StrategyResult:
    strategy: str
    text: str
    iterations: int
    tokens: int = 0
    ok: bool = True
    trace: list[dict] = field(default_factory=list)


async def run(strategy: str, messages: list[dict], model, tool, *, verifier=None, save_memory=None) -> StrategyResult:
    """`model(msgs, opts)` → {"content", "tool_calls", "tokens"}; `tool(nombre, args)` → str; `verifier(texto)` → (ok, motivo);
    `save_memory(texto, origen)` guarda la lección de reflexion."""
    traza: list[dict] = []
    tokens = 0

    async def m(msgs, opts=None):
        nonlocal tokens
        r = await model(msgs, opts or {})
        tokens += int(r.get("tokens") or 0)
        return r

    if strategy == "direct":
        r = await m(messages)
        return StrategyResult("direct", r.get("content", ""), 1, tokens, True, traza)

    if strategy == "react":
        r = await run_loop(messages, lambda x: m(x), tool, limits=Limits(max_iter=3), on_event=traza.append)
        return StrategyResult("react", r.text, r.iterations, tokens, r.stop_reason is None, traza)

    if strategy == "plan_execute":
        plan, replanes, its = None, 0, 0
        while plan is None and replanes <= 1:
            r = await m(messages + [{"role": "user", "content": "Haz un plan de como mucho 5 pasos en JSON."}],
                        {"format": PLAN_SCHEMA})
            its += 1
            try:
                d = json.loads(r.get("content", ""))
                plan = d if valid_plan(d) else None
            except ValueError:
                plan = None
            if plan is None:
                replanes += 1
        if plan is None:
            return StrategyResult("plan_execute", "No pude hacer un plan válido.", its, tokens, False, traza)
        traza.append({"type": "plan", "pasos": len(plan["pasos"])})
        resultados, replanificado = [], False
        i = 0
        while i < len(plan["pasos"]):
            paso = plan["pasos"][i]
            r = await run_loop(messages + [{"role": "user", "content": f"Paso {i + 1}: {paso['objetivo']}. Éxito si: {paso['criterio']}"}],
                               lambda x: m(x), tool, limits=Limits(max_iter=3), on_event=traza.append)
            its += r.iterations
            if r.stop_reason is not None and not replanificado:
                replanificado = True                             # un paso falló: replanificar UNA vez
                rp = await m(messages + [{"role": "user", "content": f"El paso «{paso['objetivo']}» falló. Replanifica en JSON."}],
                             {"format": PLAN_SCHEMA})
                try:
                    nuevo = json.loads(rp.get("content", ""))
                    if valid_plan(nuevo):
                        plan, i = nuevo, 0
                        traza.append({"type": "replan"})
                        continue
                except ValueError:
                    pass
            resultados.append(r.text)
            i += 1
        return StrategyResult("plan_execute", "\n".join(resultados), its, tokens, True, traza)

    if strategy == "reflexion":
        r = await run_loop(messages, lambda x: m(x), tool, limits=Limits(max_iter=3), on_event=traza.append)
        ok, motivo = verifier(r.text) if verifier else (True, "")
        if ok:
            return StrategyResult("reflexion", r.text, r.iterations, tokens, True, traza)
        lec = await m(messages + [{"role": "assistant", "content": r.text},
                                  {"role": "user", "content": f"Falló: {motivo}. Escribe una lección de como mucho 2 frases."}])
        leccion = " ".join(re.split(r"(?<=[.!?])\s+", lec.get("content", "").strip())[:2])
        if save_memory and leccion:
            save_memory(leccion, "inferido")
        traza.append({"type": "leccion", "texto": leccion[:200]})
        r2 = await run_loop(messages + [{"role": "system", "content": f"Lección de un intento anterior: {leccion}"}],
                            lambda x: m(x), tool, limits=Limits(max_iter=3), on_event=traza.append)
        ok2, _ = verifier(r2.text) if verifier else (True, "")
        return StrategyResult("reflexion", r2.text, r.iterations + r2.iterations + 1, tokens, ok2, traza)

    raise ValueError(f"estrategia desconocida: {strategy}")
