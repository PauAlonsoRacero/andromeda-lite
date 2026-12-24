"""1.3 fase 2 — pasos del agente medidos: cascada y métricas de herramientas."""
import asyncio

import pytest

from app.agent.events import EventBus
from app.agent.loop import AgentLoop, ModelReply
from app.agent.tools import ToolContext, default_registry
from app.core.workspace import Workspace
from app.metrics.agent_spans import MAX_RUNS, AgentSpanStore
from app.metrics.query import METRICS, query_metric, tool_summary



def call(name, **a):
    return {"name": name, "arguments": a}


def guion(*replies):
    it = iter(replies)

    async def chat(messages, opts):
        return next(it)
    return chat


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    w = Workspace(root=root.resolve())
    w.checkpoint = w.versions.begin("c", "t", "agente")
    return w


NOW = 1_800_000_000.0


def spans(*items):
    return [{"kind": k, "name": n, "start_ms": s, "ms": m, "ok": ok, **({"denied": True} if d else {})} for k, n, s, m, ok, d in items]


def test_store_roundtrip_and_no_args_leak(tmp_path):
    st = AgentSpanStore(tmp_path / "s.db")
    assert st.runs() == [] and st.run(1) is None and st.tool_rows(0) == []
    sp = spans(("llm", "m", 0, 800, True, False), ("tool", "read_file", 800, 40, True, False), ("tool", "run_command", 850, 300, False, False),
               ("tool", "write_file", 1200, 0, False, True), ("llm", "m", 1200, 500, True, False))
    rid = st.save(model="llama", rounds=2, spans=sp, total_ms=1700, ts=NOW)
    r = st.run(rid)
    assert [s["name"] for s in r["spans"]] == ["m", "read_file", "run_command", "write_file", "m"]
    assert r["spans"][1]["start_ms"] == 800 and r["total_ms"] == 1700
    runs = st.runs()
    assert runs[0]["steps"] == 5 and runs[0]["errors"] == 1          # la denegación NO cuenta como error
    cols = {x[1] for x in __import__("sqlite3").connect(tmp_path / "s.db").execute("PRAGMA table_info(agent_spans)")}
    assert not ({"args", "result", "arguments", "content"} & cols)
    assert st.save(model="x", rounds=0, spans=[], total_ms=0) is None   # un turno vacío no se guarda


def test_store_keeps_only_recent_runs(tmp_path):
    st = AgentSpanStore(tmp_path / "s.db")
    for i in range(MAX_RUNS + 7):
        st.save(model="m", rounds=1, spans=spans(("llm", "m", 0, 1, True, False)), total_ms=1, ts=NOW + i)
    assert len(st.runs(limit=200)) == 200 and len(st.runs(limit=MAX_RUNS + 50)) == MAX_RUNS


def test_tool_metrics_separate_denied_from_errors():
    rows = [{"ts": NOW - 10, "tool": "a", "ms": 100, "ok": 1, "denied": 0}, {"ts": NOW - 9, "tool": "a", "ms": 300, "ok": 0, "denied": 0},
            {"ts": NOW - 8, "tool": "b", "ms": 50, "ok": 0, "denied": 1}]
    assert query_metric("tool_calls", rows, 3600, now=NOW)["meta"]["total"] == 2
    assert query_metric("tool_error_rate", rows, 3600, now=NOW)["meta"]["total"] == 50.0
    assert METRICS["tool_latency_p95"]["source"] == "tools"
    s = {x["tool"]: x for x in tool_summary(rows)}
    assert s["a"]["calls"] == 2 and s["a"]["errors"] == 1 and s["a"]["error_rate"] == 50.0
    assert s["b"]["calls"] == 0 and s["b"]["denied"] == 1 and s["b"]["error_rate"] is None and s["b"]["p95"] is None


def test_loop_measures_llm_and_tools_in_order(ws):
    (ws.root / "f.txt").write_text("hola")
    got = {}
    bus = EventBus()
    bus.subscribe("fin_de_turno", lambda ev: got.update(ev))
    chat = guion(ModelReply("", [call("list_dir"), call("read_file", path="f.txt")]), ModelReply("fin"))
    loop = AgentLoop(default_registry(), chat, ToolContext(ws), bus=bus, model="m1")
    asyncio.run(loop.run([{"role": "user", "content": "x"}]))
    kinds = [(s["kind"], s["name"]) for s in got["spans"]]
    # Las dos lecturas corren en paralelo: su orden relativo no está garantizado, el de las llamadas al modelo sí.
    assert kinds[0] == ("llm", "m1") and kinds[-1] == ("llm", "m1")
    assert sorted(kinds[1:-1]) == [("tool", "list_dir"), ("tool", "read_file")]
    starts = [s["start_ms"] for s in got["spans"]]
    assert starts == sorted(starts) and all(s["ms"] >= 0 and s["ok"] for s in got["spans"])
    assert got["model"] == "m1" and got["total_ms"] >= starts[-1]


def test_loop_failed_tool_is_ok_false_and_reported_on_bus(ws):
    seen = []
    bus = EventBus()
    bus.subscribe("despues_de_herramienta", lambda ev: seen.append((ev["name"], ev["ok"], ev["ms"] >= 0)))
    chat = guion(ModelReply("", [call("read_file", path="no-existe.txt")]), ModelReply("fin"))
    asyncio.run(AgentLoop(default_registry(), chat, ToolContext(ws), bus=bus).run([{"role": "user", "content": "x"}]))
    assert seen == [("read_file", False, True)]


def test_incognito_records_nothing(ws, tmp_path):
    st = AgentSpanStore(tmp_path / "s.db")
    bus = EventBus(incognito=True)
    bus.subscribe("fin_de_turno", lambda ev: st.save(model="m", rounds=1, spans=ev["spans"], total_ms=1))
    chat = guion(ModelReply("", [call("list_dir")]), ModelReply("fin"))
    asyncio.run(AgentLoop(default_registry(), chat, ToolContext(ws), bus=bus).run([{"role": "user", "content": "x"}]))
    assert st.runs() == []


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from fastapi.testclient import TestClient

    from app import create_app
    with TestClient(create_app()) as c:
        yield c, tmp_path


def test_api_runs_run_tools_and_groups(client):
    import time
    c, tmp = client
    assert c.get("/api/metrics/agent/runs").json() == {"runs": []}
    assert c.get("/api/metrics/agent/runs/1").status_code == 404
    st = AgentSpanStore(tmp / "agent_spans.db")
    rid = st.save(model="m", rounds=1, total_ms=1000, ts=time.time() - 60,
                  spans=spans(("llm", "m", 0, 500, True, False), ("tool", "read_file", 500, 20, True, False), ("tool", "run_command", 520, 400, False, False)))
    assert c.get("/api/metrics/agent/runs").json()["runs"][0]["errors"] == 1
    r = c.get(f"/api/metrics/agent/runs/{rid}").json()
    assert [s["kind"] for s in r["spans"]] == ["llm", "tool", "tool"]
    t = c.get("/api/metrics/agent/tools?range=1h").json()
    assert {x["tool"]: x["calls"] for x in t["tools"]} == {"read_file": 1, "run_command": 1}
    assert c.get("/api/metrics/agent/tools?range=9y").status_code == 422
    q = c.get("/api/metrics/query?metric=tool_calls&range=1h&group=tool").json()
    assert set(q["groups"]) == {"read_file", "run_command"}
    assert c.get("/api/metrics/query?metric=tool_calls&range=1h&group=model").status_code == 422
    assert c.get("/api/metrics/query?metric=latency_p95&range=1h&group=tool").status_code == 422
    assert any(m["id"] == "tool_calls" for m in c.get("/api/metrics/catalog").json()["metrics"])


@pytest.mark.parametrize("incognito", [False, True])
def test_agent_job_route_persists_spans_unless_incognito(tmp_path, monkeypatch, incognito):
    """Por la ruta real: un trabajo con una herramienta deja su cascada guardada; en incógnito no deja nada."""
    import time

    import app.routes.agent as ar
    from app.agent import capabilities as caps_mod
    (tmp_path / "ws").mkdir()
    (tmp_path / "ws" / "f.txt").write_text("hola")
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    replies = iter([ModelReply("", [call("read_file", path="f.txt")], usage={"prompt_eval_count": 10, "eval_count": 2}), ModelReply("listo")])

    def fabrica(base, model, **k):
        async def chat(messages, opts):
            return next(replies)
        return chat
    monkeypatch.setattr(ar, "make_chat", fabrica)

    async def caps(*a, **k):
        return caps_mod.ModelCaps(tools=True)
    monkeypatch.setattr(ar, "model_capabilities", caps)
    ar._METERS.clear()
    from fastapi.testclient import TestClient

    from app import create_app
    with TestClient(create_app()) as c:
        jid = c.post("/api/agent/jobs", json={"messages": [{"role": "user", "content": "lee f.txt"}], "model": "m", "incognito": incognito}).json()["job_id"]
        end = time.time() + 8
        while time.time() < end:
            if c.get(f"/api/agent/jobs/{jid}").json()["status"] == "done":
                break
            time.sleep(0.05)
        runs = c.get("/api/metrics/agent/runs").json()["runs"]
        if incognito:
            assert runs == []
            return
        assert len(runs) == 1 and runs[0]["steps"] == 3 and runs[0]["errors"] == 0
        r = c.get(f"/api/metrics/agent/runs/{runs[0]['id']}").json()
        assert [(s["kind"], s["name"]) for s in r["spans"]] == [("llm", "m"), ("tool", "read_file"), ("llm", "m")]
        assert r["spans"][0]["tokens_in"] == 10 and r["model"] == "m"
