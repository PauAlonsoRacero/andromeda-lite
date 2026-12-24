"""Auditoría 3 dic: cancelar `purge_loop` durante el retardo inicial debe terminar la tarea (antes entraba en el bucle de 24 h)."""
import asyncio

from app.memory import vector_index


def test_cancelar_purge_loop_termina_la_tarea():
    async def go():
        t = asyncio.create_task(vector_index.purge_loop(object(), startup_delay_s=60, every_s=60))
        await asyncio.sleep(0.05)
        t.cancel()
        try:
            await asyncio.wait_for(t, 2)
        except asyncio.CancelledError:
            return True
        return t.cancelled() or t.done()
    assert asyncio.run(go())
