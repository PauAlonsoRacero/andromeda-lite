"""17.1/17.4 — agregados del panel de salud con eventos sintéticos; incógnito fuera; sin cuerpos."""
from app.eventlog.health import aggregate


def ev(t, run="r1", **p):
    return {"type": t, "run_id": run, "payload": p}


def test_agrega_herramientas_paradas_y_rondas():
    evs = [ev("tool_call_finished", name="read_file", ok=True, ms=10), ev("tool_call_finished", name="read_file", ok=False, ms=30),
           ev("tool_call_finished", name="fetch_url", ok=True, ms=500, cached=True),
           ev("state_change", state="stopped", reason="loop"), ev("state_change", state="done", rounds=4, calls=10, malformed=2),
           ev("state_change", run="r2", state="done", rounds=2, calls=5, malformed=0, cancelled=True),
           ev("compaction", kind="compacted"), ev("claim_unverified"), ev("policy_denied"), ev("approval")]
    a = aggregate(evs)
    rf = next(t for t in a["tools"] if t["name"] == "read_file")
    assert (rf["calls"], rf["ok"], rf["fail"], rf["success_rate"]) == (2, 1, 1, 0.5)
    assert a["tools"][0]["name"] == "read_file"                      # ordenadas por uso
    assert a["stops"] == {"loop": 1} and a["finished"] == 2 and a["cancelled"] == 1
    assert a["malformed_rate"] == round(2 / 15, 3) and a["runs"] == 2
    assert a["rounds_p50"] in (2.0, 4.0) and a["compactions_per_run"] == 0.5
    assert (a["claims_unverified"], a["policy_denied"], a["approvals"]) == (1, 1, 1)


def test_vacio_no_falla():
    a = aggregate([])
    assert a["runs"] == 0 and a["tools"] == [] and a["malformed_rate"] is None and a["rounds_p50"] is None
    assert aggregate(None)["finished"] == 0


def test_no_expone_cuerpos():
    a = aggregate([ev("tool_call_finished", name="x", ok=True, ms=1, result="SECRETO-123")])
    assert "SECRETO-123" not in repr(a)


def test_ruta_y_recent_sin_incognito(tmp_path):
    from app.eventlog.store import EventLog
    log = EventLog(tmp_path / "e.db")
    log.append("s1", "tool_call_finished", {"name": "list_dir", "ok": True, "ms": 5}, run_id="a")
    log.append("s2", "state_change", {"state": "stopped", "reason": "budget"}, run_id="b")
    log.append("inc", "tool_call_finished", {"name": "SOLO_INCOGNITO", "ok": True}, run_id="c", incognito=True)
    log.flush()
    a = aggregate(log.recent())
    assert {t["name"] for t in a["tools"]} == {"list_dir"} and a["stops"] == {"budget": 1}


def test_ruta_health_summary_responde(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.routes import session_events
    from app.eventlog import get_eventlog
    log = get_eventlog(tmp_path)
    log.append("s", "tool_call_finished", {"name": "list_dir", "ok": True, "ms": 3}, run_id="r")
    log.flush()
    app = FastAPI(); app.include_router(session_events.router)
    r = TestClient(app).get("/api/session/health/summary")
    assert r.status_code == 200 and r.json()["tools"][0]["name"] == "list_dir"


def test_ttft_17_4_percentiles_solo_con_muestras():
    from app.eventlog.health import aggregate
    ev = [{"type": "llm_call", "run_id": "r", "payload": {"ms": 900, "ttft_ms": v}} for v in (100, 200, 300)]
    ev.append({"type": "llm_call", "run_id": "r", "payload": {"ms": 500}})            # sin streaming: no cuenta
    a = aggregate(ev)
    assert a["ttft_samples"] == 3 and a["ttft_p50_ms"] == 200
    assert aggregate([])["ttft_samples"] == 0
