"""HAR-A08: cancelación con espera real (asyncio.Event): corta modelo, herramienta y subagente en < 2 s."""
import asyncio
import threading
import time

import pytest

from app.agent.loop import AgentLoop, CancelFlag, Cancelled, ModelReply, cancellable
from _har_a_comun import ToolContext, call, default_registry, guion, ws  # noqa: F401


def test_wait_despierta_al_activar_incluso_desde_otro_hilo():
    async def go():
        f = CancelFlag()
        threading.Timer(0.1, f.set).start()
        t0 = time.monotonic()
        await asyncio.wait_for(f.wait(), 2)
        return time.monotonic() - t0
    assert asyncio.run(go()) < 1.0


def test_cancellable_corta_y_lanza():
    async def eterno():
        await asyncio.sleep(60)

    async def go():
        f = CancelFlag()
        asyncio.get_running_loop().call_later(0.1, f.set)
        with pytest.raises(Cancelled):
            await cancellable(eterno(), f)
        assert await cancellable(asyncio.sleep(0, result=5), CancelFlag()) == 5
    asyncio.run(go())


def test_cancelar_corta_la_llamada_al_modelo(ws):  # noqa: F811  (fixture importada de _har_a_comun)
    cerrada = []

    async def chat(messages, opts):
        try:
            await asyncio.sleep(60)                         # Ollama generando
        except asyncio.CancelledError:
            cerrada.append(True)                            # la petición HTTP se cierra al cancelar la tarea
            raise
    f = CancelFlag()
    loop = AgentLoop(default_registry(), chat, ToolContext(ws), max_rounds=3, cancel=f)

    async def go():
        asyncio.get_running_loop().call_later(0.2, f.set)
        t0 = time.monotonic()
        r = await loop.run([{"role": "user", "content": "x"}])
        return r, time.monotonic() - t0
    r, dt = asyncio.run(go())
    assert r.cancelled and dt < 2.0 and cerrada == [True]


def test_cancelar_corta_una_herramienta_lenta_y_la_expone_en_ctx(ws):  # noqa: F811  (fixture importada de _har_a_comun)
    reg = default_registry()
    orig = reg.call

    def lento(name, args, ctx, mode="act"):
        if name == "list_dir":
            for _ in range(100):
                if ctx.extra["cancel"].is_set():          # una herramienta cooperativa puede mirar la bandera
                    time.sleep(0.5)                       # y tardar en salir: el bucle no la espera
                    return "cortada"
                time.sleep(0.05)
        return orig(name, args, ctx, mode)
    reg.call = lento
    f = CancelFlag()
    eventos = []
    loop = AgentLoop(reg, guion(ModelReply(tool_calls=[call("list_dir", path=".")]), ModelReply(content="no")), ToolContext(ws),
                     max_rounds=3, cancel=f, on_event=eventos.append)

    async def go():
        asyncio.get_running_loop().call_later(0.2, f.set)
        t0 = time.monotonic()
        r = await loop.run([{"role": "user", "content": "x"}])
        return r, time.monotonic() - t0
    r, dt = asyncio.run(go())
    assert r.cancelled and dt < 2.0
    tool = [e for e in eventos if e.get("type") == "tool"]
    assert tool and tool[-1]["ok"] is False and "cancelada" in tool[-1]["result"]


def test_run_command_corta_el_proceso_al_cancelar(tmp_path):
    """HAR-A08: run_command mira ctx.extra["cancel"] y mata el comando en vez de dejarlo vivo hasta su plazo."""
    import sys
    import threading
    import time as _t
    from types import SimpleNamespace
    from app.agent import commands
    from app.agent.loop import CancelFlag
    from app.agent.tools import ToolError
    flag = CancelFlag()
    ctx = SimpleNamespace(extra={"cancel": flag}, workspace=SimpleNamespace(root=tmp_path))
    threading.Timer(0.3, flag.set).start()
    t0 = _t.monotonic()
    import asyncio
    import pytest
    with pytest.raises(ToolError, match="cancelado"):
        asyncio.run(commands._run_cancellable([sys.executable, "-c", "import time; time.sleep(30)"], ctx))
    assert _t.monotonic() - t0 < 5
