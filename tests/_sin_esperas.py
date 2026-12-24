"""Quita las esperas de UN módulo. Cambiar `asyncio.sleep` a secas lo cambia en todo el proceso: una tarea de fondo que
duerme en bucle pasa a girar sin parar en su hilo y deja sin CPU a la prueba (en Windows, hasta agotar el tiempo)."""
import asyncio
import importlib
import types


async def _nada(*_a, **_k):
    return None


def sin_esperas(monkeypatch, modulo: str) -> None:
    monkeypatch.setattr(importlib.import_module(modulo), "asyncio", types.SimpleNamespace(**{**vars(asyncio), "sleep": _nada}))
