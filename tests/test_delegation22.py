"""Presupuestos, privacidad e invalidación en tareas repetidas."""

import asyncio
import time

import pytest

from app.agent import subagents as sa
from app.agent.loop import AgentLoop, ModelReply
from app.agent.registry import build_registry
from app.agent.tools import ToolContext
from app.context.meter import ContextMeter
from app.core.workspace import Workspace
from app.inference.backend import OllamaBackend
from app.rag.bm25 import BM25Index


@pytest.mark.parametrize("team", [False, True])
def test_child_does_not_spend_generation_quota_on_prompt(tmp_path, team):
    (tmp_path / "nota.txt").write_text("Referencia 55", encoding="utf-8")
    limits = []

    async def chat(messages, opts):
        limits.append(opts["output_cap"])
        if len(limits) == 1:
            return ModelReply(
                "",
                [{"name": "read_file", "arguments": {"path": "nota.txt"}}],
                usage={"prompt_eval_count": 900, "eval_count": 20},
            )
        assert "Referencia 55" in str(messages)
        return ModelReply('{"summary":"55"}', usage={"prompt_eval_count": 1000, "eval_count": 10})

    budget = sa.Budget(max_tokens=60000 if team else None)
    result = asyncio.run(
        sa.run_subagent(
            "verificador",
            "lee nota.txt",
            registry=build_registry(),
            ctx=ToolContext(Workspace(tmp_path)),
            chat=chat,
            budget=budget,
        )
    )
    assert limits == [400, 380]
    assert result["summary"] == "55"
    assert budget.tokens_used == 1930 and budget.reserved_tokens == 0


def test_child_fails_closed(tmp_path):
    async def chat(messages, opts):
        raise RuntimeError("dato privado")

    events = []
    budget = sa.Budget(max_tokens=5000)
    with pytest.raises(RuntimeError):
        asyncio.run(
            sa.run_subagent(
                "verificador",
                "lector",
                registry=build_registry(),
                ctx=ToolContext(Workspace(tmp_path)),
                chat=chat,
                budget=budget,
                on_event=events.append,
            )
        )
    assert budget.reserved_tokens == 0
    assert [e["type"] for e in events] == ["subagent_start", "subagent_done"]
    assert not events[-1]["ok"] and "dato privado" not in str(events)


def test_child_cancelled_on_timeout(tmp_path):
    async def chat(messages, opts):
        await asyncio.sleep(10)

    async def run():
        ctx = ToolContext(Workspace(tmp_path), extra={"subagent_profiles": sa.load()})
        agent = AgentLoop(build_registry(), chat, ctx, max_seconds=0.15)
        agent._t0 = time.monotonic()
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(agent._subagent_tool(dict(name="explorador", task="lee")), agent._child_timeout())
        assert agent._sub_budget.reserved_tokens == 0
        assert agent.events[-1]["type"] == "subagent_done" and not agent.events[-1]["ok"]

    asyncio.run(run())


def test_ollama_output_cap_never_raises_limit():
    model = OllamaBackend("http://127.0.0.1:11434", "gemma4:12b", options={"num_predict": 250}, think_level="low")
    assert model.build_chat_body([], {"output_cap": 90})["options"]["num_predict"] == 90
    assert model.build_chat_body([], {"output_cap": 400})["options"]["num_predict"] == 250
    assert model.build_chat_body([], {})["options"]["num_predict"] == 250


def test_context_length(tmp_path):
    meter = ContextMeter(tmp_path / "meter.db")
    for n in (0, 1, 69, 1000, 150000):
        assert meter.estimate_length(n) == meter.estimate("x" * n)


def test_inverted_index_matches_linear_scan(tmp_path):
    index = BM25Index(tmp_path / "idx", persist=False, prune=False)
    for i in range(150):
        index.add_document(str(i), f"marte grupo{i % 20} texto{i}")
    for query in ("grupo3 grupo8 grupo3", "texto1", "marte", "xyz"):

        def rows():
            return [(h["doc_id"], h["score"]) for h in index.query(query, 10)]

        fast = rows()
        if index._lookup is not None:
            index._lookup = (*index._lookup[:3], None)
        assert rows() == fast
        index._lookup = None
    index.query("texto3")
    index.add_document("3", "verde")
    assert not index.query("texto3")
    assert index.query("verde")[0]["doc_id"] == "3"
    index.remove_document("3")
    assert not index.query("verde")


def test_delegation_focus_stays_within_visible_tools():
    from app.agent.tool_prune import nombradas

    reg = build_registry(subagents=sa.load())
    assert "subagent_run" in nombradas(reg.schemas("act"), "Delega en un subagente")
    assert "subagent_run" not in nombradas(reg.schemas("plan"), "Delega en un subagente")
    assert "read_file" not in nombradas(reg.schemas("act"), "read_file_backup")
    assert "read_file" in nombradas(reg.schemas("act"), "READ_FILE.")


def test_no_tools_intent():
    from app.agent.task_intent import classify

    for request in ("Sin herramientas, resume el informe", "Resume sin usar herramientas"):
        assert "sin_herramientas" in classify(request).signals


def test_recover_invalid_tool_only_in_child(tmp_path):
    from app.inference.ollama_http import OllamaStreamError

    seen = []

    async def chat(messages, opts):
        seen.append(opts)
        if "tools" in opts:
            raise OllamaStreamError("expected '{' in tool call")
        return ModelReply('{"message":"listo","tool_calls":[]}', usage={"eval_count": 12})

    ctx = ToolContext(Workspace(tmp_path))
    result = asyncio.run(sa.run_subagent("explorador", "lee", registry=build_registry(), ctx=ctx, chat=chat))
    assert "listo" in result["summary"]
    assert len(seen) == 2 and "format" in seen[-1]
    loop = AgentLoop(build_registry(), chat, ctx)
    with pytest.raises(OllamaStreamError):
        asyncio.run(loop.run([{"role": "user", "content": "lee"}]))


def test_recent_diagnostics_after_eviction(monkeypatch):
    from app.observability import diagnostics as diag
    from collections import deque

    monkeypatch.setattr(diag, "_events", deque())
    monkeypatch.setattr(diag, "_sizes", deque())
    monkeypatch.setattr(diag, "_bytes", 0)
    monkeypatch.setattr(diag, "_MAX_EVENTS", 3)
    monkeypatch.setattr(diag, "_enabled", True)
    monkeypatch.setattr(diag, "_seq", 0)
    monkeypatch.setattr(diag, "_to_file", lambda event: None)
    for i in range(6):
        diag.log("demo" if i % 2 else "sample", str(i))
    assert [e["seq"] for e in diag.get_events(0)] == [4, 5, 6]
    assert [e["seq"] for e in diag.get_events(4)] == [5, 6]
    assert [e["seq"] for e in diag.get_events(3, category="demo")] == [4, 6]
    assert diag.get_events(6) == []
