"""Ejecución de consultas. Los perfiles aportan sus pasos, el motor consume sus resultados."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import aclosing
from dataclasses import dataclass
from typing import TypeVar

from app.harness.turns import Surface, Turn, turn

_Result = TypeVar("_Result")


@dataclass(frozen=True)
class QueryContext:
    surface: Surface
    log: object | None
    session_id: str | None
    run_id: str | None = None
    incognito: bool = False


class QueryEngine:
    async def stream(
        self, query: QueryContext, steps: Callable[[Turn], AsyncGenerator[_Result, None]],
    ) -> AsyncGenerator[_Result, None]:
        async with turn(query.log, query.surface, query.session_id, run_id=query.run_id, incognito=query.incognito) as outcome:
            async with aclosing(steps(outcome)) as producer:
                async for item in producer:
                    yield item

    async def complete(self, query: QueryContext, execute: Callable[[Turn], Awaitable[_Result]]) -> _Result:
        async def steps(outcome: Turn):
            yield await execute(outcome)

        async with aclosing(self.stream(query, steps)) as results:
            result = await anext(results)
            # Consumir el terminal evita que el cierre normal se registre como cancelación.
            async for _ in results:
                raise RuntimeError("una consulta completa devolvió más de un resultado")
            return result


QUERY_ENGINE = QueryEngine()
