"""Cableado opt-in MAS ↔ AgentLoop/subagents: sin equipo nada cambia; con equipo, un único Budget/candado y un solo LLM en vuelo (MAS-11 parcial)."""
import asyncio
import json
from pathlib import Path

import pytest

from app.agent import subagents as sa
from app.agent.loop import AgentLoop, ModelReply
from app.agent.mas_team import TeamRun, team_of
from app.agent.registry import build_registry
from app.agent.tools import ToolContext
from app.core.workspace import Workspace


@pytest.fixture
def ws(tmp_path):
    w = tmp_path / "w"
    w.mkdir()
    (w / "nota.txt").write_text("hola", encoding="utf-8")
    return w


def _perfiles():
    return {k: v for k, v in sa.load().items() if k != "lector"}


def _guion(*resp):
    it = iter(resp)

    async def chat(messages, opts):
        return next(it)
    return chat


def _llama(nombre="explorador", tarea="mira"):
    return ModelReply("", [{"name": "subagent_run", "arguments": {"name": nombre, "task": tarea}}])


def _hijo(texto="listo"):
    return ModelReply(json.dumps({"summary": texto, "citations": []}))


def test_sin_equipo_nada_cambia(ws):
    ctx = ToolContext(Workspace(ws), extra={"subagent_profiles": _perfiles()})
    assert team_of(ctx) is None and team_of(ToolContext(Workspace(ws))) is None
    ctx.extra["mas_team"] = "no soy un TeamRun"
    assert team_of(ctx) is None                                                     # solo un TeamRun explícito activa algo
    loop = AgentLoop(build_registry(subagents=_perfiles()), _guion(_llama(), _hijo(), ModelReply("fin")), ctx)
    r = asyncio.run(loop.run([{"role": "user", "content": "hazlo"}]))
    assert r.text == "fin" and isinstance(loop._sub_budget, sa.Budget) and loop._sub_budget.used == 1 and loop._sub_budget.max_tokens is None


def test_con_equipo_el_bucle_usa_su_presupuesto_y_candado(tmp_path, ws):
    team = TeamRun("run-1", tmp_path / "m.db", max_calls=3, max_tokens=10_000)
    ctx = ToolContext(Workspace(ws), extra={"subagent_profiles": _perfiles(), "mas_team": team})
    loop = AgentLoop(build_registry(subagents=_perfiles()), _guion(_llama(), _hijo(), ModelReply("fin")), ctx)
    r = asyncio.run(loop.run([{"role": "user", "content": "hazlo"}]))
    assert r.text == "fin" and loop._sub_budget is team.budget and team.budget.used == 1 and team.budget.tokens_used > 0
    assert loop._sub_lock is team.lock
    team.close()


def test_el_hijo_no_hereda_el_equipo_ni_amplia_permisos(tmp_path, ws):
    team = TeamRun("run-1", tmp_path / "m.db")
    ctx = ToolContext(Workspace(ws), extra={"mas_team": team, "project_id": "p"})
    assert sa.safe_extra(ctx.extra) == {"project_id": "p"}
    team.close()


async def test_presupuesto_compartido_de_llamadas_y_tokens(tmp_path, ws):
    team = TeamRun("r", tmp_path / "m.db", max_calls=2, max_tokens=None)
    ctx = ToolContext(Workspace(ws))
    reg = build_registry()
    kw = dict(registry=reg, chat=_guion(*[_hijo() for _ in range(5)]), ctx=ctx, specs=_perfiles())
    run = team.child_runner(**kw)
    await run("explorador", "uno")
    await run("verificador", "dos")
    with pytest.raises(sa.SubagentError, match="cuota"):
        await run("explorador", "tres")                                             # el cupo no se reinicia por rol ni por llamada
    t2 = TeamRun("r2", tmp_path / "m2.db", max_calls=10, max_tokens=1)
    await t2.run_child("explorador", "uno", **kw)
    with pytest.raises(sa.SubagentError, match="tokens"):
        await t2.run_child("explorador", "dos", **kw)
    assert t2.budget.tokens_used >= 1
    team.close()
    t2.close()


async def test_hijos_concurrentes_se_serializan_una_peticion_llm_en_vuelo(tmp_path, ws):
    team = TeamRun("r", tmp_path / "m.db", max_calls=5)
    en_vuelo = {"n": 0, "max": 0}

    async def chat(messages, opts):
        en_vuelo["n"] += 1
        en_vuelo["max"] = max(en_vuelo["max"], en_vuelo["n"])
        await asyncio.sleep(0.02)
        en_vuelo["n"] -= 1
        return _hijo()
    run = team.child_runner(registry=build_registry(), chat=chat, ctx=ToolContext(Workspace(ws)), specs=_perfiles())
    await asyncio.gather(run("explorador", "a"), run("explorador", "b"), run("verificador", "c"))
    assert en_vuelo["max"] == 1 and team.budget.used == 3
    team.close()


def test_tareas_y_pizarra_comparten_base_sin_pisarse(tmp_path):
    team = TeamRun("r", tmp_path / "m.db")
    team.tasks.add_task("t1", "r")
    e = team.board.post("r", "run", "hecho", "lead", [], "s")
    c = team.tasks.claim("w")
    assert c.task_id == "t1" and team.board.get(e)["status"] == "unverified"
    with pytest.raises(ValueError):
        TeamRun("", Path(tmp_path / "x.db"))
    team.close()
