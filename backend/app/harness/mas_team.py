"""agent/mas_team.py — cableado OPT-IN del motor MAS al AgentLoop/subagents (MAS-11 parcial).

Nada de esto se activa solo: el flujo actual (`subagent_run`, lector) es idéntico mientras `ctx.extra["mas_team"]` no exista. Quien quiera un
equipo crea un `TeamRun` y lo pone en `ctx.extra["mas_team"]` (o lo usa directamente desde una plantilla de `mas_modes`).

  · Un ÚNICO `Budget` compartido por todos los hijos del equipo (llamadas y tokens): ni el lector ni `subagent_run` reinician el cupo.
  · Un candado asyncio serializa a los hijos; además cada llamada al modelo pasa por `single_model.generation_slot` (ver inference/backend.py),
    así que hay como máximo UNA petición LLM en vuelo y todos comparten el LLM activo (AUD-007). No se carga un modelo por agente.
  · Profundidad 1, herramientas = lista blanca ∩ padre ∩ solo lectura, y contexto por lista positiva: lo decide `run_subagent`, no este módulo.
  · El resultado vuelve como DATOS (`as_data`); nunca se concede autoridad por venir del equipo.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

from app.harness import subagents as sa
from app.agent.mas_board import Blackboard
from app.agent.mas_contract import ContractRegistry
from app.agent.mas_mailbox import Mailbox
from app.agent.mas_tasks import TaskRepository

MAX_TEAM_CALLS = 12
MAX_TEAM_TOKENS = 60_000


def team_of(ctx) -> "TeamRun | None":
    """El equipo activo del contexto, o None (opt-in: sin él nada cambia)."""
    t = (getattr(ctx, "extra", None) or {}).get("mas_team")
    return t if isinstance(t, TeamRun) else None


class TeamRun:
    def __init__(self, run_id: str, db_path: str | Path, *, max_calls: int = MAX_TEAM_CALLS, max_tokens: int | None = MAX_TEAM_TOKENS,
                 max_active: int = 1, clock=None) -> None:
        if not run_id:
            raise ValueError("run_id obligatorio")
        kw = {"clock": clock} if clock else {}
        self.run_id = run_id
        self.board = Blackboard(db_path, **kw)
        self.tasks = TaskRepository(db_path, max_active=max_active, **kw)       # Lite: un solo trabajo activo
        self.mailbox = Mailbox(db_path, **kw)                                   # NEW-17: buzón del equipo (misma base)
        self.contracts = ContractRegistry()
        self.budget = sa.Budget(max_calls=max(1, int(max_calls)), max_tokens=max_tokens)
        self.lock = asyncio.Lock()

    def close(self) -> None:
        self.board.close()
        self.tasks.close()
        self.mailbox.close()

    def cancel(self) -> dict:
        """Cancelación del padre: retira los mensajes pendientes del run (NEW-17) y cancela sus tareas no terminadas (NEW-39)."""
        return {"messages": self.mailbox.cancel_run(self.run_id), "tasks": self.tasks.cancel_run(self.run_id)}

    async def run_child(self, name: str, task: str, inputs: dict | None = None, *, registry, chat, ctx, engine=None, cancel=None,
                        parent_only=None, specs=None, on_event=None) -> dict:
        """Lanza un hijo con el presupuesto y el candado del equipo. Lanza SubagentError si el cupo se agotó."""
        async with self.lock:
            return await sa.run_subagent(name, task, inputs, registry=registry, chat=chat, ctx=ctx, engine=engine, cancel=cancel,
                                         budget=self.budget, parent_only=parent_only, specs=specs, on_event=on_event)

    def child_runner(self, **kw):
        """Callable `(name, task, inputs) → dict` para inyectar en las plantillas de `mas_modes`."""
        async def _run(name: str, task: str, inputs: dict | None = None) -> dict:
            return await self.run_child(name, task, inputs, **kw)
        return _run
