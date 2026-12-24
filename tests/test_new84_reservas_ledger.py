"""NEW-84 — reservas atómicas en el presupuesto compartido de subagentes (MAS-11): dos agentes no gastan la misma reserva,
conciliación medido/estimado, cancelación y límites efectivos explicados (un hijo en marcha puede pasarse: el exceso se mide)."""
import asyncio
import threading

import pytest

from app.agent import subagents as sa
from app.agent.loop import ModelReply
from app.agent.registry import build_registry
from app.agent.tools import ToolContext
from app.core.workspace import Workspace


def test_dos_agentes_no_gastan_la_misma_reserva_hilos():
    b = sa.Budget(max_calls=50, max_tokens=1000)
    concedidas, errores = [], []
    barrera = threading.Barrier(20)

    def pedir():
        barrera.wait()
        try:
            concedidas.append(b.reserve(100))
        except sa.SubagentError as exc:
            errores.append(str(exc))
    hs = [threading.Thread(target=pedir) for _ in range(20)]
    for h in hs:
        h.start()
    for h in hs:
        h.join()
    assert sum(r.tokens for r in concedidas) <= 1000
    assert len(concedidas) == 10 and len(errores) == 10
    assert b.explain()["reserved_tokens"] == 1000 and b.explain()["available_tokens"] == 0


def test_reserva_parcial_y_agotada():
    b = sa.Budget(max_calls=5, max_tokens=500)
    r1 = b.reserve(400)
    r2 = b.reserve(400)                       # solo quedan 100: se concede lo que queda, no lo de otro
    assert (r1.tokens, r2.tokens) == (400, 100)
    with pytest.raises(sa.SubagentError, match="presupuesto de tokens"):
        b.reserve(10)


def test_conciliacion_medido_estimado_y_exceso():
    b = sa.Budget(max_calls=5, max_tokens=1000)
    r = b.reserve(300)
    b.settle(r, 450, estimated=False)        # un hijo ya en marcha se pasó de su reserva: se mide, no se esconde
    e = b.explain()
    assert e["tokens_used"] == 450 and e["reserved_tokens"] == 0 and e["overrun_tokens"] == 150
    r2 = b.reserve(100)
    b.settle(r2, 80, estimated=True)
    e = b.explain()
    assert e["estimated_tokens"] == 80 and e["measured_tokens"] == 450 and e["tokens_used"] == 530
    b.settle(r2, 999)                        # idempotente: conciliar dos veces no cuenta dos veces
    assert b.explain()["tokens_used"] == 530
    assert "exceder" in e["note"] or "pasar" in e["note"]


def test_cancelar_devuelve_reserva_y_cupo():
    b = sa.Budget(max_calls=1, max_tokens=100)
    r = b.reserve(100)
    with pytest.raises(sa.SubagentError):
        b.reserve(1)
    b.cancel(r)
    b.cancel(r)                              # idempotente
    e = b.explain()
    assert e["reserved_tokens"] == 0 and e["calls_used"] == 0 and e["cancelled"] == 1
    assert b.reserve(50).tokens == 50


def test_sin_tope_de_tokens_no_reserva_tokens():
    b = sa.Budget(max_calls=2)
    r = b.reserve(400)
    assert r.tokens is None and b.explain()["available_tokens"] is None


@pytest.fixture
def ctx(tmp_path):
    return ToolContext(Workspace(tmp_path), extra={})


def test_dos_subagentes_concurrentes_no_comparten_reserva(ctx, monkeypatch):
    """Con el MISMO Budget y en paralelo (asyncio.gather), el segundo hijo recibe solo lo que queda y su bucle se limita a eso."""
    vistos = []
    orig = sa.AgentLoop if hasattr(sa, "AgentLoop") else None
    from app.agent import loop as loopmod
    real = loopmod.AgentLoop

    class Espia(real):
        def __init__(self, *a, **k):
            vistos.append(k.get("max_tokens"))
            super().__init__(*a, **k)
    monkeypatch.setattr(loopmod, "AgentLoop", Espia)

    async def chat(messages, opts):
        await asyncio.sleep(0.01)
        return ModelReply('{"summary": "ok"}', usage={"prompt_eval_count": 100, "eval_count": 20})
    b = sa.Budget(max_calls=5, max_tokens=500)          # lector pide max_output_tokens (≥ 400) por hijo

    async def dos():
        return await asyncio.gather(*(sa.run_subagent("lector", "t", {}, registry=build_registry(), chat=chat, ctx=ctx, budget=b)
                                      for _ in range(2)))
    r = asyncio.run(dos())
    assert len(r) == 2
    assert sum(v for v in vistos) <= 500, vistos     # las dos reservas juntas no pasan del tope
    e = b.explain()
    assert e["reserved_tokens"] == 0 and e["calls_used"] == 2 and e["tokens_used"] == 240
    del orig
