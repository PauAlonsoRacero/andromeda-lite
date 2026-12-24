"""Regresiones de permisos, tiempo y memoria con datos sintéticos."""
import time
from unittest.mock import AsyncMock

from app.agent.loop import AgentLoop
from app.agent.permissions import PermissionEngine
from app.agent.tools import ToolContext, default_registry
from app.agent.phase_router import Decision
from app.core.workspace import Workspace
from app.memory.recall import render_lines
from test_orquestador_fases_17dic import _fake_loop
from test_orq_c2_recursos_17dic import _r


async def test_declined_same_target_only(tmp_path):
    ws = Workspace(root=tmp_path)
    for name in ("a.txt", "b.txt"):
        (tmp_path/name).write_text("a")
    reg = default_registry()
    approve = AsyncMock(return_value=False)
    loop = AgentLoop(reg, None, ToolContext(ws), engine=PermissionEngine(reg, ws, mode="ask"), approver=approve)
    assert not (await loop._with_engine("edit_file", {"path":"a.txt","old_string":"a","new_string":"b"}))[0]
    assert not (await loop._with_engine("write_file", {"path":"./a.txt","content":"b"}))[0]
    assert approve.await_count == 1
    assert (await loop._with_engine("read_file", {"path":"a.txt"}))[0]
    assert not (await loop._with_engine("write_file", {"path":"b.txt","content":"b"}))[0]
    assert approve.await_count == 2


async def test_expired_after_approval(tmp_path):
    ws = Workspace(root=tmp_path)
    (tmp_path/"a.txt").write_text("original")
    reg = default_registry()
    async def approve(req):
        loop._t0 = time.monotonic()-100
        return True
    loop = AgentLoop(reg, None, ToolContext(ws), engine=PermissionEngine(reg, ws, mode="ask"),
                     approver=approve, max_seconds=50)
    loop._t0 = time.monotonic()
    result = await loop._run_call({"name":"write_file","arguments":{"path":"a.txt","content":"otro"}})
    assert "tiempo" in result and (tmp_path/"a.txt").read_text()=="original"


async def test_switch_rechecks_remaining_time():
    router, activated = _r()
    loop = _fake_loop([])
    loop.max_seconds = 20
    loop._t0 = time.monotonic()
    router._guard = AsyncMock(return_value=(True, "ok", {"coste_s":{"total":3}}))
    async def probe(*args):
        loop._t0 = time.monotonic()-19
    router._probe = probe
    result = await router._switch(loop, [], Decision("switch","salida","plan_completo","pequeno:4b","velocidad"),3)
    assert result == (False, "sin_tiempo") and not activated


def test_recall_distinguishes_technical_terms():
    values = ["Uso C", "Uso C++", "Uso C#", "Nivel -3", "Nivel 3"]
    assert render_lines([dict(content=s) for s in values+values]) == ["- "+s for s in values]
    assert render_lines([dict(content="A", belief="inferred")], extra=[dict(content="A")]) == ["- A"]


def test_memory_metadata_omits_query_and_result(tmp_path):
    loop = AgentLoop(default_registry(), None, ToolContext(Workspace(root=tmp_path)))
    entries = []
    loop._log = lambda kind, **data: entries.append((kind, data))
    loop._to_eventlog(dict(type="tool", name="memory_search", ok=True,
                           args=dict(query="dato-privado"), result="resultado-privado"))
    assert [k for k,_ in entries]==["tool_call_finished","memory_inject"]
    assert "privado" not in repr(entries)


def test_trace_skips_building_private_data(tmp_path, monkeypatch):
    from app.observability import diagnostics
    monkeypatch.setattr(diagnostics, "content_logging_enabled", lambda:False)
    class NeverSerialize:
        def __str__(self):
            raise AssertionError("El cuerpo privado se serializó sin permiso")
    loop = AgentLoop(default_registry(), None, ToolContext(Workspace(root=tmp_path)))
    loop._emit(type="tool", name="memory_read", result=NeverSerialize(), ok=True)
    assert loop.events[0]["ok"]
