"""P57 contrato de eventos · P58 SSE ≡ polling · P59 persistencia y ciclo de vida."""
import threading

import pytest

from app.core.runs.events import InvalidEvent, RunEmitter, RunEvent, validate
from app.core.runs.store import RunStore
from app.core.runs.transport import EventBuffer, SSEDecoder, empty_state, poll_client, reduce, replay, to_sse


def guion(em: RunEmitter):
    em.emit("run.started", kind="chat", model="m")
    em.emit("phase.changed", phase="thinking")
    em.emit("task.updated", task_id="t1", status="in_progress", title="Buscar")
    em.emit("tool.started", call_id="c1", tool="web_search")
    em.emit("tool.finished", call_id="c1", tool="web_search", ok=True, ms=12.0)
    for trozo in ["Hola ", "señor ", "ñandú 🦤 ", "中文"]:
        em.emit("message.delta", text=trozo)
    em.emit("artifact.ready", artifact_id="a1", kind="file", path="x.md")
    em.emit("usage.updated", prompt_tokens=10, completion_tokens=5)
    em.emit("run.completed", final_text_len=24)
    return em


# ── P57 ──────────────────────────────────────────────────────────────────────────────────────────
def test_secuencia_monotona_y_terminal():
    em = guion(RunEmitter("r1", "p1"))
    assert [e.seq for e in em.events] == list(range(1, len(em.events) + 1))
    with pytest.raises(InvalidEvent, match="terminó"):
        em.emit("phase.changed", phase="writing")


def test_eventos_invalidos_rechazados():
    em = RunEmitter("r2")
    with pytest.raises(InvalidEvent, match="primer evento"):
        em.emit("phase.changed", phase="x")
    em.emit("run.started", kind="chat")
    for tipo, kw in [("raro", {}), ("tool.started", {"tool": "x"}), ("run.failed", {"code": "inventado"}),
                     ("phase.changed", {"phase": "x", "extra": 1}), ("run.started", {"kind": "chat"})]:
        with pytest.raises(InvalidEvent):
            em.emit(tipo, **kw)
    assert em.seq == 1
    with pytest.raises(InvalidEvent):
        validate(RunEvent("r", 1, "run.started", {"kind": "c"}, schema_version=99))


def test_redaccion_y_sin_razonamiento_privado():
    em = RunEmitter("r3")
    em.emit("run.started", kind="chat", title="clave sk-abcdefghijklmnopqrstuv y api_key=supersecreto")
    assert "sk-abc" not in em.events[0].payload["title"] and "supersecreto" not in em.events[0].payload["title"]
    ev = em.emit("phase.changed", phase="x", thinking="razonamiento privado")   # se descarta antes de validar
    assert "thinking" not in ev.payload


def test_error_tipado():
    em = RunEmitter("r4")
    em.emit("run.started", kind="chat")
    em.emit("run.failed", code="model_unavailable", message="sin modelo")
    assert em.terminal == "run.failed"


# ── P58 ──────────────────────────────────────────────────────────────────────────────────────────
def _sse_por_trozos(eventos, tam):
    datos = b"".join(to_sse(e) for e in eventos)
    dec, out = SSEDecoder(), []
    for i in range(0, len(datos), tam):
        out += dec.feed(datos[i:i + tam])
    return out


@pytest.mark.parametrize("tam", [1, 3, 7, 64, 10_000])
def test_sse_y_polling_mismo_estado_utf8_fragmentado(tam):
    em = guion(RunEmitter("r5"))
    buf = EventBuffer("r5")
    s_poll, cur = empty_state(), 0
    for e in em.events:
        buf.push(e)
        s_poll, cur = poll_client(buf, s_poll, cur)
    s_sse = replay(_sse_por_trozos(em.events, tam))
    assert s_sse == s_poll and s_sse["text"] == "Hola señor ñandú 🦤 中文" and s_sse["status"] == "completed"


def test_duplicados_y_reconexion_con_snapshot():
    em = guion(RunEmitter("r6"))
    buf = EventBuffer("r6", max_events=4)                   # retención corta: el cliente que llega tarde recibe snapshot
    for e in em.events:
        buf.push(e)
        buf.push(e)                                          # duplicado
    r = buf.since(0)
    assert r["snapshot"] is not None
    s, _ = poll_client(buf, None, 0)
    assert s == replay([e.as_dict() for e in em.events])
    d = [e.as_dict() for e in em.events]
    assert replay(d + d) == replay(d)                        # deduplicación por seq


def test_error_con_texto_parcial_y_final_sin_texto():
    em = RunEmitter("r7")
    em.emit("run.started", kind="chat")
    em.emit("message.delta", text="Empecé a responder")
    em.emit("run.failed", code="timeout", message="tardó demasiado")
    s = replay([e.as_dict() for e in em.events])
    assert s["text"] == "Empecé a responder" and s["error"]["code"] == "timeout" and s["status"] == "failed"
    em2 = RunEmitter("r8")
    em2.emit("run.started", kind="chat")
    em2.emit("run.completed", final_text_len=0)
    assert replay([e.as_dict() for e in em2.events])["status"] == "completed"


def test_hueco_detectado():
    s = reduce(empty_state(), {"run_id": "r", "seq": 1, "type": "run.started", "payload": {"kind": "c"}})
    s = reduce(s, {"run_id": "r", "seq": 4, "type": "message.delta", "payload": {"text": "x"}})
    assert s["gaps"] == [(2, 3)]


def test_final_se_conserva_hasta_ack_o_ttl():
    reloj = [1000.0]
    buf = EventBuffer("r9", clock=lambda: reloj[0])
    em = RunEmitter("r9")
    buf.push(em.emit("run.started", kind="chat"))
    buf.push(em.emit("run.completed"))
    assert not buf.expired()
    reloj[0] += 601
    assert buf.expired()
    b2 = EventBuffer("r10")
    b2.ack()
    assert b2.expired()


def test_api_jobs_con_cursor(monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    from app.routes import chat_jobs as cj
    with TestClient(create_app()) as c:
        job = {"text": "", "phase": "thinking", "phrase": None, "specialist": None, "meta": None, "error": None, "done": True, "ts": 9e12}
        job["emitter"], job["buffer"] = RunEmitter("jx"), EventBuffer("jx")
        cj._emit(job, "run.started", kind="chat")
        cj._emit(job, "message.delta", text="hola")
        cj._emit(job, "run.completed")
        cj._jobs["jx"] = job
        r = c.get("/api/chat/jobs/jx", params={"cursor": 0}).json()
        assert [e["type"] for e in r["events"]] == ["run.started", "message.delta", "run.completed"] and r["cursor"] == 3
        assert c.get("/api/chat/jobs/jx", params={"cursor": 3}).json()["events"] == []
        assert "jx" in cj._jobs                                  # con cursor no se descarta hasta el ack
        assert c.post("/api/chat/jobs/jx/ack").json()["acked"] and "jx" not in cj._jobs


# ── P59 ──────────────────────────────────────────────────────────────────────────────────────────
@pytest.fixture
def store(tmp_path):
    s = RunStore(tmp_path / "runs.db")
    yield s
    s.close()


def test_reinicio_marca_interrumpidas(tmp_path):
    s = RunStore(tmp_path / "runs.db")
    em = RunEmitter("a", "p1", sinks=[s.record])
    s.start("a", project_id="p1", kind="chat")
    em.emit("run.started", kind="chat")
    em.emit("tool.started", call_id="c", tool="write_file")
    s.close()
    s2 = RunStore(tmp_path / "runs.db")
    assert s2.recover_after_restart() == 1 and s2.get("a")["status"] == "interrupted"
    assert [e["type"] for e in s2.events("a")] == ["run.started", "tool.started"]        # nada se reejecuta
    s2.close()


def test_terminal_no_vuelve_y_cancelacion(store):
    store.start("b", project_id=None, kind="chat")
    em = RunEmitter("b", sinks=[store.record])
    em.emit("run.started", kind="chat")
    assert store.request_cancel("b") and store.cancel_requested("b")
    em.emit("run.cancelled", by="user", effects=["escribió notas.md"])
    assert store.get("b")["status"] == "cancelled" and not store.request_cancel("b")
    store.record(RunEvent("b", 99, "phase.changed", {"phase": "x"}))
    assert store.get("b")["status"] == "cancelled"


def test_cancelacion_concurrente(store):
    store.start("c", project_id=None, kind="chat")
    res = []
    hilos = [threading.Thread(target=lambda: res.append(store.request_cancel("c"))) for _ in range(8)]
    [h.start() for h in hilos]
    [h.join() for h in hilos]
    assert all(res) and store.cancel_requested("c")


def test_aislamiento_entre_proyectos_e_incognito(store):
    store.start("p1run", project_id="p1", kind="chat")
    store.start("p2run", project_id="p2", kind="chat")
    assert [r["id"] for r in store.list("p1")] == ["p1run"]
    assert store.get("p2run", project_id="p1") is None
    assert not store.start("inc", project_id="p1", kind="chat", incognito=True) and store.get("inc") is None


def test_checkpoint_sin_secretos(store):
    store.start("d", project_id=None, kind="agent")
    store.checkpoint("d", 3, {"historial": "token=abcdef123456", "thinking": "privado", "paso": 2})
    cp = store.last_checkpoint("d")
    assert "abcdef123456" not in str(cp) and "thinking" not in cp and cp["paso"] == 2


def test_retencion(tmp_path):
    reloj = [1_000_000.0]
    s = RunStore(tmp_path / "r.db", max_runs=3, max_age_days=1, clock=lambda: reloj[0])
    for i in range(5):
        s.start(f"r{i}", project_id=None, kind="chat")
        RunEmitter(f"r{i}", sinks=[s.record]).emit("run.started", kind="chat")
        s.record(RunEvent(f"r{i}", 2, "run.completed", {}))
        reloj[0] += 10
    s.enforce_retention()
    assert len(s.list()) == 3
    reloj[0] += 3 * 86400
    s.enforce_retention()
    assert s.list() == []
    s.close()
