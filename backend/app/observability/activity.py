"""core/activity.py — cuándo fue la última generación (para trabajos en reposo: consolidación de memoria P15)."""
from __future__ import annotations

import time

_ultima = 0.0
_en_curso = 0


def touch() -> None:
    global _ultima
    _ultima = time.monotonic()


def begin() -> None:
    global _en_curso
    _en_curso += 1
    touch()


def end() -> None:
    global _en_curso
    _en_curso = max(0, _en_curso - 1)
    touch()


def idle_seconds(now: float | None = None) -> float:
    if _en_curso:
        return 0.0
    return (now if now is not None else time.monotonic()) - _ultima if _ultima else float("inf")
