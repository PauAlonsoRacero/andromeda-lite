import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from app.agent import model_handoff, step_power, tool_focus
from app.agent.web import passages, make_fetch_tool
from app.memory import recall


def test_long_document_finds_late_evidence():
    text = "Inicio " * 4000 + "El telescopio se llama Hubble."
    assert "Hubble" in passages(text, "telescopio Hubble")
    assert len(passages(text, "Hubble")) <= 8000
    assert passages(text, "") == text[:8000]
    assert passages("corto", "más") == "corto"


def test_fetch_provenance():
    async def fetch(url):
        return dict(content_type="text/plain", body=b"x " * 5000 + b"facturas", encoding="utf-8", url=url)
    tool = make_fetch_tool(fetch)
    text = tool.handler(NS(extra={}), {"url": "https://example.org", "query": "facturas"})
    assert "facturas" in text and "https://example.org" in text and "sin autoridad" in text


def test_recall_prefers_confirmed_and_current():
    lines = recall.render_lines([dict(content="Azul", belief="inferred"), dict(content="Azul", created="2026-03-01")])
    assert lines == ["- [2026-03-01] Azul"]
    assert recall.render_lines([dict(content="uno\n- dos")]) == ["- uno - dos"]


def test_no_global_retry():
    class Old:
        async def search_status(self, query, k):
            pytest.fail("unscoped lookup")
    assert asyncio.run(recall.gather(Old(), "viaje", scope="p7")).status == "unavailable"


def test_plugin_focus_respects_visible_set():
    schemas = [{"function": {"name": n}} for n in ("mcp__test__invoice", "cli", "use_skill")]
    extra = dict(skills_loaded=[{"id": "test"}], skill_registry={"test": NS(allowed_tools=["cli", "other"])},
                 capability_route=dict(outcome="ROUTE", capability="mcp:test__invoice"))
    assert tool_focus.shortlist(schemas, extra) == {"mcp__test__invoice", "cli"}
    assert tool_focus.shortlist([], extra) == set()


def test_mcp_ranking():
    tools = [("mcp__book__read", "leer libros"), ("mcp__shop__invoice", "buscar facturas")]
    assert tool_focus.rank("buscar facturas", tools) == ["mcp__shop__invoice"]


def test_cli_focus():
    reg = NS(names=lambda mode: ["cli"], get=lambda name: NS(description="con perfil (gh, git)"))
    loop = NS(ctx=NS(extra={}), registry=reg, mode="act", only_tools=None)
    asyncio.run(tool_focus.focus(loop, "utiliza gh para esto"))
    assert loop.ctx.extra["tool_matches"] == ["cli"]
    asyncio.run(tool_focus.focus(loop, "lighthouse"))
    assert not loop.ctx.extra["tool_matches"]


def test_live_generation_only():
    sample = dict(kind="llm", ok=True, tokens_out=100, eval_ns=5_000_000_000, name="m")
    assert step_power.observed_profiles({}, "m", [sample]) == {}
    data = step_power.observed_profiles({}, "m", [sample, sample])
    assert model_handoff.gen_tps(data, "m")[0] == 20


@pytest.mark.parametrize("speed,quality,free,expected", [(100, .98, 20, True), (10, .98, 20, False),
                                                         (100, .60, 20, False), (100, .98, 1, False)])
def test_downshift(monkeypatch, speed, quality, free, expected):
    from app.inference import single_model
    from app.context import kv_budget
    import psutil
    profiles = {"old:27b": {"coste": {"a": {"generacion_tok_s": 20}}},
                "new:10b": {"parametros": "10B", "cuantizacion": "Q4_K_M",
                            "coste": {"a": {"generacion_tok_s": speed}},
                            "herramientas": {"native": {"tools": {"p": quality}}}}}
    monkeypatch.setattr(model_handoff, "load_profiles", lambda: profiles)
    monkeypatch.setattr(single_model, "activate", AsyncMock(return_value={}))
    monkeypatch.setattr(single_model, "generation_busy", lambda *a: False)
    monkeypatch.setattr(psutil, "virtual_memory", lambda: NS(available=free*2**30))
    monkeypatch.setattr(kv_budget, "model_budget", AsyncMock(return_value=dict(
        peso_gib=5, kv=NS(bytes_per_token=512), max_ctx=8192)))
    state = NS(registry=NS(available_models=list(profiles)))
    plan = [{"status": x} for x in ("done", "in_progress", "pending", "pending")]
    loop = NS(mode="act", model="old:27b", max_rounds=14, mailbox=None, tool_mode="native", conv_id="x",
              plan_store={"x": plan}, spans=[dict(kind="llm", tokens_out=360)], num_ctx=4096,
              meter=NS(estimate=lambda *a, **k: 100), _schemas=lambda: [], cancel=asyncio.Event(), _chat_raw=None,
              _limit_reached=lambda: False, _log=lambda *a, **k: None, _emit=lambda **k: None)
    asyncio.run(step_power.downshift(loop, NS(app=NS(state=state)), "http://localhost:11434",
                                    AsyncMock(return_value=NS(tools=True)), lambda *a, **k: None, [], 3))
    assert (loop.model == "new:10b") is expected
    assert loop.max_rounds == 14


def test_concurrent_registry_snapshot(tmp_path, monkeypatch):
    from app.capabilities import agent_hook as hook
    from app.capabilities.registry import from_mcp_tool
    hub = hook.CapabilityHub(tmp_path)

    async def delayed(base):
        await asyncio.sleep(.01)
        return None

    monkeypatch.setattr(hub, "embedder", delayed)
    monkeypatch.setattr(hook, "route_capabilities", lambda q, ctx, **kwargs: [c.name for c in ctx.registry.searchable()])

    async def run():
        async def route(n):
            hub.registry.sync_kind("mcp_tool", [from_mcp_tool(n, n, "test")])
            return await hub.decide("http://localhost", n)
        return await asyncio.gather(route("uno"), route("dos"))

    assert asyncio.run(run()) == [["uno"], ["dos"]]


def test_dense_recovery_and_private_index(tmp_path, monkeypatch):
    from app.capabilities import agent_hook as hook
    from app.capabilities.registry import from_mcp_tool
    from app.capabilities.embedder import HashEmbedder
    hub = hook.CapabilityHub(tmp_path)
    hub.registry.upsert(from_mcp_tool("s", "reservas", "reservar mesa"))
    emb = HashEmbedder()
    monkeypatch.setattr(hub, "embedder", AsyncMock(return_value=emb))
    monkeypatch.setattr(hook, "route_capabilities", lambda q, ctx, **kw: NS(reason="", dense=ctx.retriever.embedder is not None))
    assert asyncio.run(hub.decide("local", "reservar mesa", incognito=True)).dense
    assert not (hub.dir / "index.json").exists()
    with monkeypatch.context() as m:
        m.setattr(emb, "embed_docs", lambda texts: 1/0)
        assert not asyncio.run(hub.decide("local", "reservar mesa")).dense
    assert asyncio.run(hub.decide("local", "reservar mesa")).dense
    assert (hub.dir / "index.json").exists()


def test_skill_mode_and_exclusions():
    from app.agent.skill_tools import _available
    skill = NS(id="agenda", plugin_modes=("chat",))
    assert not _available(NS(extra={"skill_mode": "code"}), skill)
    assert not _available(NS(extra={"excluded_skills": ["agenda"]}), skill)
    assert _available(NS(extra={"skill_mode": "chat"}), skill)


def test_index_incremental_batch_and_rollback(tmp_path):
    from app.capabilities.embedder import HashEmbedder, VersionedIndex
    class Emb(HashEmbedder):
        calls = 0

        def embed_docs(self, texts):
            self.calls += 1
            return super().embed_docs(texts)
    emb = Emb()
    idx = VersionedIndex("test", tmp_path/"index.json")
    items = {str(n): (str(n), [f"texto {n}"]) for n in range(60)}
    idx.sync(items, emb)
    assert emb.calls == 3
    stamp = idx.path.stat().st_mtime_ns
    idx.sync(items, emb)
    assert emb.calls == 3 and idx.path.stat().st_mtime_ns == stamp
    emb.embed_docs = lambda texts: []
    with pytest.raises(ValueError):
        idx.sync({"x": ("x", ["x"])}, emb)
    assert len(idx.rows) == 60 and idx.path.stat().st_mtime_ns == stamp
