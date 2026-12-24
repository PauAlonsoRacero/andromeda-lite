"""Ciclo de vida común de los turnos de Chat, Code y Artifacts."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import aclosing, asynccontextmanager
from dataclasses import dataclass
from time import perf_counter
from typing import Literal
from uuid import uuid4

Surface = Literal["chat", "code", "artifact", "agent"]


@dataclass
class Turn:
    state: str = "running"


@asynccontextmanager
async def turn(
    log, surface: Surface, session_id: str | None, *, run_id: str | None = None,
    incognito: bool = False,
) -> AsyncIterator[Turn]:
    """Marca inicio y fin sin guardar contenido, incluso tras desconexión o cancelación."""
    result = Turn()
    started = perf_counter()
    run = run_id or uuid4().hex
    session = session_id or run
    if log is not None and not incognito:
        log.submit(session, "turn_started", {"surface": surface}, run_id=run)
    try:
        yield result
    except (asyncio.CancelledError, GeneratorExit):
        if result.state == "running":
            result.state = "cancelled"
        raise
    except Exception:
        result.state = "error"
        raise
    else:
        if result.state == "running":
            result.state = "done"
    finally:
        if log is not None and not incognito:
            log.submit(session, "turn_finished", {
                "surface": surface,
                "state": result.state,
                "elapsed_ms": round((perf_counter() - started) * 1000),
            }, run_id=run)


async def stream_turn(source, *, log, session_id: str | None, run_id: str, incognito: bool):
    """Propaga SSE y cierra su productor inmediatamente cuando se corta el consumidor."""
    from app.harness.engine import QUERY_ENGINE, QueryContext

    context = QueryContext("chat", log, session_id, run_id, incognito)
    async with aclosing(QUERY_ENGINE.stream(context, source)) as items:
        async for item in items:
            yield item
