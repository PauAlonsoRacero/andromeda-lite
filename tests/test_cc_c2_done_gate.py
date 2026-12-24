"""CC-01 · puerta de cierre: estado explícito, reintentos configurables, rondas agotadas = parcial con salida."""
import asyncio

import pytest

from app.agent import done_gate as dg
from app.agent.loop import AgentLoop, ModelReply
from app.agent.tools import ToolContext, default_registry
from app.agent.verify_step import MAX_RETRIES, Verifier, VerifyOutcome
from app.core.workspace import Workspace


def test_retries_from_acota_y_cae_al_defecto(monkeypatch):
    monkeypatch.delenv("ANDROMEDA_VERIFY_RETRIES", raising=False)
    assert dg.retries_from({}) == MAX_RETRIES
    assert dg.retries_from({"verify_retries": 4}) == 4
    assert dg.retries_from({"verify_retries": 99}) == dg.MAX_RETRIES_CAP
    assert dg.retries_from({"verify_retries": -3}) == 0
    assert dg.retries_from({"verify_retries": "x"}) == MAX_RETRIES
    monkeypatch.setenv("ANDROMEDA_VERIFY_RETRIES", "1")
    assert dg.retries_from({}) == 1 and dg.retries_from({"verify_retries": 3}) == 3


def test_settle_estados():
    assert dg.settle(VerifyOutcome("verified", footer="✔ Verificado"), can_retry=True).state == "verified"
    d = dg.settle(VerifyOutcome("assumed", footer="⚠ Asumido: x"), can_retry=True)
    assert d.state == "unverified" and "sin verificar" in d.footer
    d = dg.settle(VerifyOutcome("failed", retry="corrige", attempts=1, detail="boom"), can_retry=True)
    assert d.retry == "corrige" and d.footer == ""
    d = dg.settle(VerifyOutcome("failed", retry="corrige", attempts=1, detail="TypeError en a.py"), can_retry=False)
    assert d.state == "partial" and not d.retry and "TypeError en a.py" in d.footer and "parcial" in d.footer


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    w = Workspace(root=root.resolve())
    w.checkpoint = w.versions.begin("c", "turno", "agente")
    return w


def guion(*replies):
    it = iter(replies)

    async def chat(messages, opts):
        return next(it)
    return chat


def runner(*res):
    it = iter(res)
    llamadas = []

    async def r(argv, cwd, timeout):
        llamadas.append(argv)
        return next(it)
    r.llamadas = llamadas
    return r


def call(name, **a):
    return {"name": name, "arguments": a}


def test_typecheck_roto_no_cierra_como_completado(ws):
    chat = guion(ModelReply("", [call("write_file", path="a.py", content="x: int = 'a'\n")]), ModelReply("Listo.", []),
                 ModelReply("Sigo igual.", []), ModelReply("Nada.", []))
    v = Verifier("mypy a.py", ws.root, runner(*[(1, "a.py:1: error: Incompatible types", False)] * 4), max_retries=1)
    evs = []
    loop = AgentLoop(default_registry(), chat, ToolContext(ws), tool_mode="native", mode="act", verifier=v, on_event=evs.append, max_rounds=10)
    r = asyncio.run(loop.run([{"role": "user", "content": "haz a.py"}]))
    assert "✘ No pude" in r.text and "Incompatible types" in r.text and "Estado: parcial" in r.text
    assert r.done_state == "partial" and v.attempts == 2
    rep = [e for e in evs if e["type"] == "verify_report"]
    assert rep and rep[-1]["state"] == "partial"
    assert [e for e in evs if e["type"] == "done"][-1]["done_state"] == "partial"


def test_parar_por_limite_con_ediciones_queda_sin_verificar(ws):
    # max_rounds=2: la 2.ª ronda es el turno final forzado (sin verificación): se declara «sin verificar».
    chat = guion(ModelReply("", [call("write_file", path="a.py", content="1")]), ModelReply("Listo.", []))
    v = Verifier("pytest -q", ws.root, runner((1, "FAILED test_a", False)))
    loop = AgentLoop(default_registry(), chat, ToolContext(ws), tool_mode="native", mode="act", verifier=v, max_rounds=2)
    r = asyncio.run(loop.run([{"role": "user", "content": "x"}]))
    assert r.done_state == "unverified" and r.stop_reason == "rounds" and "Sin verificar" in r.text and "Listo." in r.text


def test_verificado_marca_estado(ws):
    chat = guion(ModelReply("", [call("write_file", path="a.py", content="1")]), ModelReply("Listo.", []))
    loop = AgentLoop(default_registry(), chat, ToolContext(ws), tool_mode="native", mode="act",
                     verifier=Verifier("pytest -q", ws.root, runner((0, "ok", False))))
    r = asyncio.run(loop.run([{"role": "user", "content": "x"}]))
    assert r.done_state == "verified" and "✔ Verificado" in r.text


def test_verify_declarado_sin_verificacion_automatica_se_dice_y_no_se_ejecuta(ws):
    from types import SimpleNamespace
    chat = guion(ModelReply("", [call("write_file", path="a.py", content="1")]), ModelReply("Listo.", []))
    instr = SimpleNamespace(verify="pytest -q", rules=[], rules_for=lambda t: [])
    loop = AgentLoop(default_registry(), chat, ToolContext(ws), tool_mode="native", mode="act", instructions=instr)
    r = asyncio.run(loop.run([{"role": "user", "content": "x"}]))
    assert r.done_state == "unverified" and "Sin verificar" in r.text and "pytest -q" in r.text


def test_sin_ediciones_no_hay_estado(ws):
    loop = AgentLoop(default_registry(), guion(ModelReply("Hola.", [])), ToolContext(ws), tool_mode="native", mode="act",
                     verifier=Verifier("pytest", ws.root, runner()))
    r = asyncio.run(loop.run([{"role": "user", "content": "hola"}]))
    assert r.done_state is None and r.text == "Hola."


def test_settle_sin_rondas_deja_parcial_con_la_salida_real():
    d = dg.settle(VerifyOutcome("failed", retry="x", attempts=2, detail="E   assert 1 == 2"), can_retry=False)
    assert d.state == "partial" and "assert 1 == 2" in d.footer
