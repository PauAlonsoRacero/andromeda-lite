"""Fase 4 (backend): el bucle registra plan, salidas, skills y memoria en el registro de eventos; rewind solo añade."""
import pytest

from app.eventlog.store import EventLog
from app.eventlog.types import EVENT_TYPES, TOOL_KIND


def test_new_event_types_and_tool_kinds():
    assert {"rewind", "step_reopened"} <= EVENT_TYPES
    assert TOOL_KIND["create_document"] == "file_write" and TOOL_KIND["use_skill"] == "skill_load"
    assert TOOL_KIND["memory_read"] == "memory_inject"


def _loop_with_log(tmp_path):
    from app.agent.loop import AgentLoop
    lp = AgentLoop.__new__(AgentLoop)
    lp.eventlog = EventLog(tmp_path / "e.db")
    lp.session_id, lp.run_id, lp.incognito = "s", "r", False
    return lp


def test_loop_logs_todo_output_skill(tmp_path):
    lp = _loop_with_log(tmp_path)
    lp._to_eventlog({"type": "tool", "name": "update_plan", "ok": True, "args": {"items": [{"text": "Leer", "status": "done"}, "Escribir"]}, "result": "ok"})
    lp._to_eventlog({"type": "tool", "name": "use_skill", "ok": True, "args": {"name": "docx"}, "result": "x"})
    lp._to_eventlog({"type": "output_created", "path": "outputs/a.docx", "format": "docx", "size": 10, "sha256": "ab"})
    lp._to_eventlog({"type": "tool", "name": "create_document", "ok": True, "args": {"path": "outputs/a.docx"}, "result": "x"})
    lp.eventlog.flush()
    evs = lp.eventlog.events("s")
    by = {}
    for e in evs:
        by.setdefault(e["type"], []).append(e["payload"])
    assert by["todo_update"][0]["steps"] == [{"text": "Leer", "status": "done"}, {"text": "Escribir", "status": "pending"}]
    assert by["skill_load"][0]["title"] == "docx"
    assert by["output_created"][0]["name"] == "a.docx" and by["output_created"][0]["kind"] == "docx"
    assert by["file_write"][0]["path"] == "outputs/a.docx"


def test_failed_update_plan_is_not_logged(tmp_path):
    lp = _loop_with_log(tmp_path)
    lp._to_eventlog({"type": "tool", "name": "update_plan", "ok": False, "args": {"items": ["x"]}, "result": "error"})
    lp.eventlog.flush()
    assert not [e for e in lp.eventlog.events("s") if e["type"] == "todo_update"]


def test_rewind_endpoint_appends_only(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    c = TestClient(create_app())
    from app.routes.session_events import _log
    class R:  # noqa: D401
        class app:  # noqa: N801
            class state: pass
    log = _log(R)
    log.append("conv1", "todo_update", {"steps": [{"text": "a", "status": "done"}]})
    log.append("conv1", "todo_update", {"steps": [{"text": "a", "status": "done"}, {"text": "b", "status": "pending"}]})
    before = c.get("/api/session/conv1/events").json()["events"]
    r = c.post("/api/session/conv1/rewind", json={"to_seq": 1})
    assert r.status_code == 200 and r.json()["seq"] == 3
    after = c.get("/api/session/conv1/events").json()["events"]
    assert after[:2] == before and after[2]["type"] == "rewind" and after[2]["payload"] == {"to_seq": 1}
    for bad in (9, -1, "x", True):
        assert c.post("/api/session/conv1/rewind", json={"to_seq": bad}).status_code == 422


def test_memory_write_logged_as_updated_without_the_saved_text(tmp_path):
    """Fase 19: «Memoria · Actualizada». Solo el nombre del archivo de memoria; el dato guardado no entra en el registro."""
    lp = _loop_with_log(tmp_path)
    lp._to_eventlog({"type": "tool", "name": "memory_write", "ok": True, "args": {"path": "tu/preferencias", "line": "le gusta el café"}, "result": "ok"})
    lp._to_eventlog({"type": "tool", "name": "memory_write", "ok": False, "args": {"path": "tu/otro", "line": "x"}, "result": "error"})
    lp.eventlog.flush()
    mem = [e["payload"] for e in lp.eventlog.events("s") if e["type"] == "memory_inject"]
    assert len(mem) == 1 and mem[0]["state"] == "updated" and mem[0]["title"] == "tu/preferencias"
    assert "café" not in str(mem[0])


def test_done_event_carries_call_and_malformed_counts(tmp_path):
    """16.3: la tasa de llamadas mal formadas por ejecución queda en el registro (objetivo de Pau: más de 1 de cada 20 = problema)."""
    lp = _loop_with_log(tmp_path)
    lp.total_calls, lp.malformed_calls = 20, 2
    lp._to_eventlog({"type": "done", "rounds": 3, "cancelled": False})
    lp.eventlog.flush()
    done = [e["payload"] for e in lp.eventlog.events("s") if e["type"] == "state_change"][-1]
    assert done["calls"] == 20 and done["malformed"] == 2
