"""NOPROG (30-nov): parada por progreso nulo. Ollama FALSO y determinista.

Antes: un modelo que varía los argumentos y recibe siempre lo mismo («Sin resultados.») no repetía llamada ni fallaba, así que
el bucle llegaba al tope de rondas. Ahora: aviso a las 2 rondas sin nada nuevo, replanificación única a las 4 y parada después.
"""
from __future__ import annotations

import asyncio
import itertools
import sys
import tempfile
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

from app.agent import budget  # noqa: E402
from app.agent.loop import AgentLoop, ModelReply  # noqa: E402
from app.agent.tools import Tool, ToolContext, default_registry  # noqa: E402
from app.core.workspace import Workspace  # noqa: E402

Q = {"type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"]}


def _ws() -> Workspace:
    root = Path(tempfile.mkdtemp()) / "ws"
    root.mkdir()
    w = Workspace(root=root.resolve())
    w.checkpoint = w.versions.begin("c", "t", "a")
    return w


def _correr(salida, *, max_rounds=15, mutating=False):
    """El modelo llama SIEMPRE a `buscar` con argumentos distintos; `salida(i)` decide qué devuelve la herramienta."""
    n = itertools.count()
    vistos = []

    async def chat(msgs, opts):
        vistos.append(sum(len(str(m.get("content") or "")) for m in msgs))
        i = next(n)
        return ModelReply("", tool_calls=[{"name": "buscar", "arguments": {"q": f"variante {i}"}}])
    llamadas = itertools.count()
    reg = default_registry()
    reg.register(Tool("buscar", "Busca.", Q, lambda c, a: salida(next(llamadas)), read_only=not mutating))
    lp = AgentLoop(reg, chat, ToolContext(_ws()), tool_mode="native", max_rounds=max_rounds)
    r = asyncio.run(lp.run([{"role": "user", "content": "encuentra la función foo"}]))
    return lp, r, vistos


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("ANDROMEDA_NOPROG_STOP", raising=False)
    monkeypatch.delenv("ANDROMEDA_NOPROG_WARN", raising=False)


def test_variar_argumentos_sin_resultados_para_antes_del_tope():
    lp, r, vistos = _correr(lambda i: "Sin resultados.")
    assert r.stop_reason == "no_progress"
    assert r.rounds < 15                                                # antes: 15 (tope de rondas)
    tipos = [(e.get("type"), e.get("kind") or e.get("reason")) for e in lp.events]
    assert ("loop_warning", "no_progress") in tipos and ("replanned", "no_progress") in tipos
    assert "sin obtener nada nuevo" in r.text


def test_resultados_que_cambian_no_paran():                             # un sondeo con progreso/tiempo que cambia es legítimo
    lp, r, _ = _correr(lambda i: f"en curso: {i * 10} %", max_rounds=8)
    assert r.stop_reason == "rounds"
    assert not any(e.get("kind") == "no_progress" for e in lp.events)


def test_escribir_cuenta_como_progreso():
    lp, r, _ = _correr(lambda i: "ok", max_rounds=8, mutating=True)
    assert r.stop_reason != "no_progress"


def test_apagado_con_variable(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_NOPROG_STOP", "0")
    _lp, r, _ = _correr(lambda i: "Sin resultados.", max_rounds=8)
    assert r.stop_reason == "rounds"


def test_detector_puro_umbrales_y_perdon():
    d = budget.RepetitionDetector(noprog_warn=2, noprog_stop=4)
    assert [d.observe_round([("a", "x")]) for _ in range(5)] == ["ok", "ok", "warn", "warn", "stop"]
    d.forgive("a")
    assert d.observe_round([("a", "x")]) == "ok"
    assert d.observe_round([("a", "y")]) == "ok" and d._stale == 0     # algo nuevo reinicia la cuenta
    assert d.observe_round([("a", "  y \n")]) == "ok" and d._stale == 1  # espacios normalizados: no es nuevo
    assert d.observe_round([]) == "ok"


def test_medicion_rondas_y_contexto_ahorrados():
    """Banco simulado: llamadas al modelo con y sin la parada (cada una relee el prompt entero; se anota en DECISIONES)."""
    _lp, con, v_con = _correr(lambda i: "Sin resultados.")
    import os
    os.environ["ANDROMEDA_NOPROG_STOP"] = "0"
    try:
        _lp, sin, v_sin = _correr(lambda i: "Sin resultados.")
    finally:
        del os.environ["ANDROMEDA_NOPROG_STOP"]
    assert sin.rounds == 15 and len(v_sin) == 15                        # antes: 15 llamadas al modelo (tope)
    assert con.rounds <= 9 and len(v_con) <= 9                          # ahora: 9 (aviso en la 3.ª, replan en la 5.ª, parada)


def test_errores_repetidos_los_sigue_gestionando_el_detector_de_fallos():
    from app.agent.tools import ToolError

    def rota(i):
        raise ToolError("no funciona")
    _lp, r, _ = _correr(rota, max_rounds=30)
    assert r.stop_reason == "tool_failing"
