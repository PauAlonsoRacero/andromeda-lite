"""cancel.py — cancelación que se puede esperar (HAR-A08). La comparten el bucle, el relevo de modelo y las herramientas."""
from __future__ import annotations

import asyncio


class CancelFlag:
    """HAR-A08: bandera de cancelación que además se puede ESPERAR. `set()` despierta al instante a quien espere (`wait()`), de modo
    que el bucle corta la llamada al modelo (la petición HTTP a Ollama se cierra al cancelar la tarea) o la herramienta en curso sin
    esperar a que terminen. Se puede activar desde otro hilo. Sigue siendo compatible con el uso antiguo (`is_set()`)."""

    def __init__(self) -> None:
        self._set = False
        self._waiters: list[tuple[asyncio.Event, asyncio.AbstractEventLoop]] = []

    def set(self) -> None:
        self._set = True
        waiters, self._waiters = self._waiters, []
        for ev, lp in waiters:
            try:
                running = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            if running is lp:
                ev.set()
            elif not lp.is_closed():
                lp.call_soon_threadsafe(ev.set)

    def is_set(self) -> bool:
        return self._set

    async def wait(self) -> None:
        if self._set:
            return
        ev = asyncio.Event()
        item = (ev, asyncio.get_running_loop())
        self._waiters.append(item)
        try:
            if self._set:                                # se activó entre la comprobación y el registro
                return
            await ev.wait()
        finally:                                         # sin fuga: el waiter se retira siempre (terminó la llamada o se canceló)
            try:
                self._waiters.remove(item)
            except ValueError:
                pass


class Cancelled(Exception):
    """HAR-A08: la tarea en curso (modelo o herramienta) se cortó porque el usuario canceló."""


async def cancellable(coro, cancel: CancelFlag):
    """Ejecuta `coro` y lo cancela en cuanto se active `cancel` (sin esperar a que termine). Lanza `Cancelled`."""
    if cancel.is_set():
        coro.close()
        raise Cancelled()
    task = asyncio.ensure_future(coro)
    waiter = asyncio.ensure_future(cancel.wait())
    try:
        done, _ = await asyncio.wait({task, waiter}, return_when=asyncio.FIRST_COMPLETED)
    except asyncio.CancelledError:
        task.cancel()
        waiter.cancel()
        raise
    if task in done:
        waiter.cancel()
        return task.result()
    task.cancel()
    try:
        await task
    except BaseException:                                # noqa: BLE001 — lo que pase dentro al cancelar ya no importa
        pass
    raise Cancelled()
