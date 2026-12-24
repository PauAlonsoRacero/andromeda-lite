"""Fase 0.4 — registro de eventos: orden bajo concurrencia, replay en seq=n, incógnito sin filas, privacidad y API."""
import asyncio
import sqlite3
import threading

import pytest

from app.agent.loop import AgentLoop, ModelReply
from app.agent.tools import ToolContext, default_registry
from app.core.workspace import Workspace
from app.eventlog import EVENT_TYPES, EventLog
from app.eventlog.store import COMPRESS_OVER, replay


@pytest.fixture
def log(tmp_path):
    return EventLog(tmp_path / "events.db")


def test_seq_correlativo_y_replay_en_seq_n(log):
    log.append("s", "todo_update", {"steps": ["a", "b"]})
    log.append("s", "file_read", {"path": "x.md"})
    log.append("s", "file_write", {"path": "y.md"})
    log.append("s", "output_created", {"name": "y.md", "kind": "md", "size": 10})
    log.append("s", "tool_call_finished", {"name": "write_file", "ok": True})
    assert [e["seq"] for e in log.events("s")] == [1, 2, 3, 4, 5]
    r2 = log.replay("s", upto=2)
    assert r2["seq"] == 2 and r2["files_read"] == ["x.md"] and r2["files_written"] == [] and r2["outputs"] == []
    r5 = log.replay("s")
    assert r5["seq"] == 5 and r5["files_written"] == ["y.md"] and r5["outputs"][0]["name"] == "y.md" and r5["tools"] == {"write_file": 1}
    assert r5["todo"] == ["a", "b"]


def test_mil_eventos_concurrentes_sin_desorden(log):
    def w(k):
        for i in range(100):
            log.append("c", "state_change", {"state": f"{k}-{i}"})
    hilos = [threading.Thread(target=w, args=(k,)) for k in range(10)]
    [h.start() for h in hilos]
    [h.join() for h in hilos]
    evs = log.events("c", limit=5000)
    assert [e["seq"] for e in evs] == list(range(1, 1001))
    assert all(a["ts"] <= b["ts"] + 1e-3 for a, b in zip(evs, evs[1:], strict=False))
    for k in range(10):                                       # el orden de cada hilo se conserva
        mios = [int(e["payload"]["state"].split("-")[1]) for e in evs if e["payload"]["state"].startswith(f"{k}-")]
        assert mios == sorted(mios)


def test_submit_en_segundo_plano_mantiene_el_orden(log):
    for i in range(200):
        log.submit("q", "state_change", {"state": i})
    log.flush()
    assert [e["payload"]["state"] for e in log.events("q")] == list(range(200))


def test_incognito_no_deja_filas_en_disco(log, tmp_path):
    for i in range(5):
        log.append("inc", "file_read", {"path": f"p{i}"}, incognito=True)
    assert len(log.events("inc")) == 5                          # en memoria, para esta sesión
    c = sqlite3.connect(tmp_path / "events.db")
    assert c.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0
    log.purge("inc")
    assert log.events("inc") == []


def test_cuerpos_solo_con_diagnostico(log, monkeypatch):
    monkeypatch.delenv("ANDROMEDA_DIAGNOSTICS", raising=False)
    log.append("p", "tool_call_finished", {"name": "read_file", "result": "contenido secreto", "path": "a.md"})
    p = log.events("p")[0]["payload"]
    assert "result" not in p and p["result_chars"] == len("contenido secreto") and p["path"] == "a.md"
    monkeypatch.setenv("ANDROMEDA_DIAGNOSTICS", "1")
    log.append("p", "tool_call_finished", {"name": "read_file", "result": "contenido secreto"})
    assert log.events("p")[1]["payload"]["result"] == "contenido secreto"


def test_payload_grande_se_comprime_y_se_lee_igual(log, tmp_path):
    grande = "x" * (COMPRESS_OVER * 3)
    log.append("g", "web_fetch", {"url": "https://e.org", "extra": grande})
    c = sqlite3.connect(tmp_path / "events.db")
    enc, blob = c.execute("SELECT enc, payload_json FROM events").fetchone()
    assert enc == "zlib" and len(blob) < len(grande) / 5
    assert log.events("g")[0]["payload"]["extra"] == grande


def test_tipo_desconocido_se_rechaza(log):
    with pytest.raises(ValueError):
        log.append("s", "inventado", {})
    assert "claim_unverified" in EVENT_TYPES and len(EVENT_TYPES) == 21   # 17 de la Fase 0 + rewind + step_reopened (Fase 4)


def test_purge_borra_solo_esa_sesion(log):
    log.append("a", "state_change", {})
    log.append("b", "state_change", {})
    assert log.purge("a") == 1
    assert log.events("a") == [] and len(log.events("b")) == 1


def test_replay_vacio():
    assert replay([])["seq"] == 0


def test_el_bucle_registra_llamadas_herramientas_y_fin(log, tmp_path):
    (tmp_path / "ws").mkdir()
    (tmp_path / "ws" / "a.md").write_text("hola")
    respuestas = [ModelReply(content="", tool_calls=[{"name": "read_file", "arguments": {"path": "a.md"}}]), ModelReply(content="listo")]

    async def chat(msgs, opts):
        return respuestas.pop(0)

    ctx = ToolContext(Workspace(root=tmp_path / "ws", versions=False))
    loop = AgentLoop(default_registry(), chat, ctx, tool_mode="native", mode="act", eventlog=log, session_id="conv1", run_id="r1")
    asyncio.run(loop.run([{"role": "user", "content": "lee a.md"}]))
    log.flush()
    tipos = [e["type"] for e in log.events("conv1")]
    assert tipos.count("llm_call") == 2 and "tool_call_started" in tipos and "tool_call_finished" in tipos
    assert "file_read" in tipos and tipos[-2:] == ["state_change", "turn_finished"]
    fr = [e for e in log.events("conv1") if e["type"] == "file_read"][0]
    assert fr["payload"]["path"] == "a.md" and fr["run_id"] == "r1"
    assert all("result" not in e["payload"] for e in log.events("conv1"))        # sin cuerpos


def test_api_events_upto_y_estado(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    from fastapi.testclient import TestClient

    from app import create_app
    from app.eventlog import get_eventlog
    lg = get_eventlog(tmp_path)
    lg.append("conv9", "file_read", {"path": "a"})
    lg.append("conv9", "file_write", {"path": "b"})
    with TestClient(create_app()) as c:
        r = c.get("/api/session/conv9/events?upto=1&state=true").json()
        assert r["count"] == 1 and r["state"]["files_read"] == ["a"] and r["state"]["files_written"] == []
        assert c.get("/api/session/conv9/events").json()["count"] == 2
        assert c.get("/api/session/nada/events").json()["count"] == 0
        assert c.get("/api/session/conv9/events?limit=0").status_code == 422
        assert c.post("/api/session/conv9/events", json={}).status_code in (403, 405)       # solo lectura


def test_borrar_la_conversacion_purga_su_registro(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    from app.eventlog import get_eventlog
    from app.routes.chats import _purge_events
    lg = get_eventlog(tmp_path)
    lg.append("c1", "state_change", {})
    lg.append("c2", "state_change", {})
    _purge_events("c1")
    assert lg.events("c1") == [] and len(lg.events("c2")) == 1
    _purge_events()                                            # borrar todo
    assert lg.events("c2") == []
