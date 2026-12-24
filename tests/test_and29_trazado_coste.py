"""AND-29: coste desconocido ≠ 0, uso reportado vs estimado, y trazado completo por run_id (RunStore + AgentSpanStore)."""
import sqlite3

from app.core.runs import inspector
from app.core.runs.events import RunEvent
from app.core.runs.store import RunStore
from app.metrics.agent_spans import AgentSpanStore, summarize_usage

SECRETO = "sk-" + "Q" * 30


def llm(cost=None, src=None, tin=10, tout=5, start=0, ms=100):
    d = {"kind": "llm", "name": "m", "start_ms": start, "ms": ms, "ok": True, "tokens_in": tin, "tokens_out": tout}
    if cost is not None:
        d["cost_usd"] = cost
    if src:
        d["usage_source"] = src
    return d


def tool(name="read_file", start=100, ms=10):
    return {"kind": "tool", "name": name, "start_ms": start, "ms": ms, "ok": True}


def test_coste_desconocido_no_es_cero():
    u = summarize_usage([llm(), tool()])
    assert u["cost_usd"] is None and u["cost_status"] == "unknown"                   # sin dato: None, nunca 0
    z = summarize_usage([llm(cost=0.0, src="reported")])
    assert z["cost_usd"] == 0.0 and z["cost_status"] == "known"                      # modelo local: 0 CONOCIDO
    p = summarize_usage([llm(cost=0.002), llm()])
    assert p["cost_status"] == "partial" and p["cost_usd"] == 0.002                  # cota inferior, y se dice
    assert summarize_usage([llm(cost=-1), llm(cost=float("nan"))])["cost_status"] == "unknown"   # valores absurdos = desconocido
    assert summarize_usage([tool()])["cost_status"] == "unknown"


def test_uso_reportado_vs_estimado_etiquetado():
    assert summarize_usage([llm(src="reported"), llm(src="reported")])["usage_source"] == "reported"
    assert summarize_usage([llm(src="estimated")])["usage_source"] == "estimated"
    assert summarize_usage([llm(src="reported"), llm(src="estimated")])["usage_source"] == "mixed"
    assert summarize_usage([llm()])["usage_source"] == "unlabeled"                   # sin etiqueta consta como tal, no como «reportado»
    assert summarize_usage([llm(src="inventado")])["usage_source"] == "unlabeled"
    assert summarize_usage([tool()])["usage_source"] is None


def test_store_persiste_etiquetas_y_migra_bases_antiguas(tmp_path):
    ruta = tmp_path / "s.db"
    c = sqlite3.connect(ruta)                                                        # esquema anterior a AND-29
    c.executescript("CREATE TABLE agent_runs(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, model TEXT, rounds INTEGER, "
                    "total_ms REAL, cancelled INTEGER DEFAULT 0);"
                    "CREATE TABLE agent_spans(run_id INTEGER NOT NULL, seq INTEGER NOT NULL, kind TEXT NOT NULL, name TEXT NOT NULL, "
                    "start_ms REAL NOT NULL, ms REAL NOT NULL, ok INTEGER NOT NULL, denied INTEGER DEFAULT 0, tokens_in INTEGER, "
                    "tokens_out INTEGER, PRIMARY KEY(run_id, seq));"
                    "INSERT INTO agent_runs(ts,model,rounds,total_ms) VALUES(1,'viejo',1,5);")
    c.commit(); c.close()
    st = AgentSpanStore(ruta)
    viejo = st.run(1)
    assert viejo["model"] == "viejo" and viejo["cost_usd"] is None and viejo["cost_status"] is None   # lo antiguo: sin dato, no 0
    rid = st.save(model="m", rounds=1, spans=[llm(cost=0.0, src="reported"), tool()], total_ms=110, run_ref="r-1")
    r = st.run(rid)
    assert r["cost_usd"] == 0.0 and r["cost_status"] == "known" and r["usage_source"] == "reported" and r["run_ref"] == "r-1"
    assert r["spans"][0]["cost_usd"] == 0.0 and r["spans"][0]["usage_source"] == "reported" and r["spans"][1]["cost_usd"] is None
    rid2 = st.save(model="m", rounds=1, spans=[llm()], total_ms=10)
    assert st.run(rid2)["cost_usd"] is None and st.run(rid2)["cost_status"] == "unknown"
    lista = {x["id"]: x for x in st.runs()}
    assert lista[rid]["cost_status"] == "known" and lista[rid2]["usage_source"] == "unlabeled"


def test_trazado_completo_por_run_id_cruza_spans_y_runs(tmp_path):
    runs = RunStore(tmp_path / "runs.db")
    spans = AgentSpanStore(tmp_path / "agent_spans.db")
    assert runs.start("run-A", project_id="p1", kind="agent")
    runs.record(RunEvent("run-A", 1, "run.started", {"kind": "agent", "model": "m"}))
    runs.record(RunEvent("run-A", 2, "tool.started", {"call_id": "c1", "tool": "read_file", "args_preview": "token=" + SECRETO}))
    runs.record(RunEvent("run-A", 3, "tool.finished", {"call_id": "c1", "tool": "read_file", "ok": True}))
    runs.record(RunEvent("run-A", 4, "usage.updated", {"prompt_tokens": 20, "completion_tokens": 8}))
    runs.record(RunEvent("run-A", 5, "run.completed", {}))
    runs.add_inspection("run-A", inspector.snapshot(None, run_id="run-A", model="m", sandbox_info=None))
    spans.save(model="m", rounds=2, spans=[llm(src="reported", cost=0.0), tool(), llm(src="reported", cost=0.0, start=120)],
               total_ms=250, run_ref="run-A")
    spans.save(model="otro", rounds=1, spans=[llm()], total_ms=5, run_ref="run-B")      # otro run: no se mezcla

    t = inspector.full_trace("run-A", run_store=runs, span_store=spans)
    assert t["schema_version"] == inspector.SCHEMA_VERSION and t["run_id"] == "run-A"
    assert t["run"]["status"] == "completed" and t["run"]["project_id"] == "p1"
    assert [e["type"] for e in t["events"]] == ["run.started", "tool.started", "tool.finished", "usage.updated", "run.completed"]
    assert len(t["inspections"]) == 1 and t["inspections"][0]["run_id"] == "run-A"
    assert t["agent"]["model"] == "m" and [s["kind"] for s in t["spans"]] == ["llm", "tool", "llm"]
    assert t["usage"]["cost_status"] == "known" and t["usage"]["cost_usd"] == 0.0 and t["usage"]["usage_source"] == "reported"
    assert t["usage"]["tokens_in"] == 20 and t["usage"]["tokens_out"] == 10
    assert t["consistency"] == {"spans_linked": True, "tool_events": 1, "tool_spans": 1, "tools_match": True}
    assert SECRETO not in repr(t)                                                       # redactado de punta a punta
    assert not ({"args", "arguments", "result", "content"} & {k for s in t["spans"] for k in s})   # sin argumentos ni resultados


def test_trazado_sin_spans_dice_desconocido_y_run_inexistente_es_none(tmp_path):
    runs = RunStore(tmp_path / "runs.db")
    spans = AgentSpanStore(tmp_path / "agent_spans.db")
    runs.start("solo", project_id=None, kind="chat")
    t = inspector.full_trace("solo", run_store=runs, span_store=spans)
    assert t["agent"] is None and t["spans"] == [] and t["usage"]["cost_status"] == "unknown" and t["usage"]["cost_usd"] is None
    assert t["consistency"]["spans_linked"] is False and t["consistency"]["tools_match"] is False
    assert inspector.full_trace("no-existe", run_store=runs, span_store=spans) is None


def test_incognito_no_deja_traza(tmp_path):
    runs = RunStore(tmp_path / "runs.db")
    assert runs.start("inc", project_id=None, kind="chat", incognito=True) is False
    runs.record(RunEvent("inc", 1, "run.started", {"kind": "chat"}), incognito=True)
    assert inspector.full_trace("inc", run_store=runs, span_store=AgentSpanStore(tmp_path / "a.db")) is None


def test_ruta_trace_de_un_run(tmp_path, monkeypatch):
    """GET /api/runs/{id}/trace: 404 si no existe; con run, devuelve el trazado completo y sin dato de coste dice «unknown»."""
    from fastapi.testclient import TestClient

    from app import create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    app = create_app()
    with TestClient(app) as c:
        app.state.run_store = RunStore(tmp_path / "runs.db")
        app.state.run_store.start("rt", project_id=None, kind="chat")
        h = {"Authorization": f"Bearer {app.state.session_token}"}
        r = c.get("/api/runs/rt/trace", headers=h)
        assert r.status_code == 200 and r.json()["run"]["id"] == "rt"
        assert c.get("/api/runs/nada/trace", headers=h).status_code == 404
