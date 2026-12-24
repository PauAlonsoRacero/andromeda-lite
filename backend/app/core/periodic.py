"""core/periodic.py — Tareas periódicas medidas y pausadas en reposo (CORE-05).

`run_every(nombre, cada_s, fn)` ejecuta `fn` cada `cada_s` segundos y anota cuánto cuesta (veces, ms total y último).
Si `pausa_en_reposo_s` se cumple (nadie usa la app desde hace ese tiempo, según `core.activity`), la vuelta se salta y
se cuenta como `skipped_idle`: no se gasta CPU ni disco tomando instantáneas que no cambian. El umbral por defecto es
ANDROMEDA_IDLE_PAUSE_MIN (15 min); 0 lo desactiva. Las estadísticas salen en GET /api/diagnostics → `periodic`.
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import os
import time

logger = logging.getLogger("andromeda.periodic")

_STATS: dict[str, dict] = {}


def idle_pause_s() -> float:
    try:
        return max(0.0, float(os.environ.get("ANDROMEDA_IDLE_PAUSE_MIN", "15")) * 60)
    except ValueError:
        return 900.0


def stats() -> dict:
    return {k: dict(v) for k, v in _STATS.items()}


async def run_every(name: str, every_s: float, fn, *, pause_when_idle_s: float | None = None, sleep=asyncio.sleep,
                    max_runs: int | None = None) -> None:
    from app.observability import activity
    st = _STATS.setdefault(name, {"every_s": every_s, "runs": 0, "skipped_idle": 0, "errors": 0, "total_ms": 0.0,
                                  "last_ms": 0.0})
    pausa = idle_pause_s() if pause_when_idle_s is None else pause_when_idle_s
    vueltas = 0
    while max_runs is None or vueltas < max_runs:
        vueltas += 1
        try:
            await sleep(every_s)
            if pausa and activity.idle_seconds() >= pausa:
                st["skipped_idle"] += 1
                continue
            t0 = time.perf_counter()
            r = fn()
            if inspect.isawaitable(r):
                await r
            ms = (time.perf_counter() - t0) * 1000
            st["runs"] += 1
            st["total_ms"] = round(st["total_ms"] + ms, 2)
            st["last_ms"] = round(ms, 2)
        except asyncio.CancelledError:
            break
        except Exception as exc:                         # noqa: BLE001 — un fallo puntual no mata el bucle
            st["errors"] += 1
            logger.debug(f"tarea periódica {name} falló: {exc}")
