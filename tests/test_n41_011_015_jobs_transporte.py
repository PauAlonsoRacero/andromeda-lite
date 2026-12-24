"""N41-011..015: jobs de chat (terminal honesto, owner, ack/cancel, límites en bytes) y SSEDecoder incremental (N41-012)."""
import asyncio
import json
import logging
import time

import pytest

from app.core.runs.events import RunEmitter
from app.core.runs.transport import MAX_STATE_TEXT, EventBuffer, SSEDecoder, reduce, empty_state

logging.disable(logging.CRITICAL)


# ── helpers ────────────────────────────────────────────────────────────────────────────────────
def _job(owner="anon", con_eventos=True):
    j = {"text": "", "phase": "thinking", "phrase": None, "specialist": None, "meta": None, "error": None,
         "done": False, "ts": time.time(), "owner": owner}
    if con_eventos:
        j["emitter"], j["buffer"] = RunEmitter("jx"), EventBuffer("jx")
        from app.routes import chat_jobs as cj
        cj._emit(j, "run.started", kind="chat")
    return j


class _Stream:
    def __init__(self, lineas):
        self.status_code = 200
        self._l = lineas

    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False
    async def aread(self): return b""

    async def aiter_lines(self):
        for x in self._l:
            yield x


def _patch(monkeypatch, lineas):
    import httpx

    class _C:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        def stream(self, *a, **k): return _Stream(lineas)
    monkeypatch.setattr(httpx, "AsyncClient", _C)


class _Req:
    class url:
        hostname = "127.0.0.1"
    base_url = "http://127.0.0.1:1/"
    app = None


def _d(c):
    return "data: " + json.dumps(c)


def _tipos(job):
    return [e["type"] for e in job["buffer"].events]


def _correr(job):
    from app.routes import chat_jobs as cj
    asyncio.run(cj._run(job, _Req(), {"prompt": "x"}, {}))


TXT = _d({"content": "Hola", "is_final": False, "metadata": {}})
FIN = _d({"content": "", "is_final": True, "metadata": {"request_id": "r"}})


# ── N41-011 ────────────────────────────────────────────────────────────────────────────────────
def test_n41_011_http200_texto_y_eof_nunca_completed(monkeypatch):
    _patch(monkeypatch, [TXT])                                     # sin final y sin [DONE]
    job = _job(); _correr(job)
    assert job["done"] and job["text"] == "Hola"                   # parcial conservado
    assert job["incomplete"] is True and job["error"]["incomplete"] is True
    t = _tipos(job)
    assert "run.completed" not in t and t.count("run.failed") == 1
    assert job["buffer"].state()["status"] == "failed"


def test_n41_011_done_sin_final_es_incompleto(monkeypatch):
    _patch(monkeypatch, [TXT, "data: [DONE]"])
    job = _job(); _correr(job)
    assert job["incomplete"] and "run.completed" not in _tipos(job)


def test_n41_011_final_normal_completa_una_vez(monkeypatch):
    _patch(monkeypatch, [TXT, FIN, "data: [DONE]"])
    job = _job(); _correr(job)
    assert job["error"] is None and not job.get("incomplete")
    assert _tipos(job).count("run.completed") == 1 and job["buffer"].state()["status"] == "completed"


def test_n41_011_error_final_no_se_sobrescribe(monkeypatch):
    _patch(monkeypatch, [_d({"content": "Ollama caído", "is_final": True, "metadata": {"error": True}}), "data: [DONE]"])
    job = _job(); _correr(job)
    assert job["error"] == {"message": "Ollama caído"} and not job.get("incomplete")
    assert _tipos(job) == ["run.failed"] or _tipos(job).count("run.failed") == 1
    assert "run.completed" not in _tipos(job)


def test_n41_011_cancelacion_no_se_sobrescribe():
    from app.routes import chat_jobs as cj

    async def go():
        job = _job()
        job["task"] = asyncio.current_task()
        cj._fail(job, {"message": "cancelled"}, "run.cancelled", by="user")
        cj._fail(job, {"message": "otro"}, code="internal", message="otro")      # segundo terminal ignorado
        return job
    job = asyncio.run(go())
    assert job["error"] == {"message": "cancelled"}
    assert job["buffer"].state()["status"] == "cancelled"


# ── N41-012 ────────────────────────────────────────────────────────────────────────────────────
def _feed(datos: bytes, cortes, fin=True):
    d, out, prev = SSEDecoder(), [], 0
    for c in [*cortes, len(datos)]:
        out += d.feed(datos[prev:c]); prev = c
    return out + (d.finish() if fin else [])


def test_n41_012_crlf_partido_en_cualquier_posicion():
    datos = (": comentario\r\ndata: {\"a\": 1}\r\n\r\n"
             "data: {\"b\":\r\ndata: 2}\r\n\r\n"                    # multi-data
             "data: {\"c\": \"añ😀\"}\r\r"                            # CR solo
             "data: {\"d\": 4}\n\n"
             "data: {\"e\": 5}\r\n").encode("utf-8")               # último evento sin línea en blanco → EOF
    ref = _feed(datos, [])
    assert ref == [{"a": 1}, {"b": 2}, {"c": "añ😀"}, {"d": 4}, {"e": 5}]
    for i in range(len(datos) + 1):
        assert _feed(datos, [i]) == ref, f"corte {i}"
    for i in range(0, len(datos), 3):
        for j in range(i, len(datos), 5):
            assert _feed(datos, [i, j]) == ref


def test_n41_012_sin_finish_el_evento_incompleto_no_se_emite():
    assert _feed(b'data: {"a": 1}\r\n', [], fin=False) == []


def test_n41_012_limites():
    with pytest.raises(ValueError):
        SSEDecoder(max_event_chars=100).feed(b"data: " + b"x" * 500 + b"\n")
    d = SSEDecoder(max_event_chars=100)
    with pytest.raises(ValueError):
        for _ in range(50):
            d.feed(b"data: xxxxxxxx\n")
    d = SSEDecoder(max_event_chars=100)
    with pytest.raises(ValueError):
        d.feed(b"x" * 500)                                              # línea pendiente sin salto


# ── N41-013 ────────────────────────────────────────────────────────────────────────────────────
def _client_usuarios(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from fastapi.testclient import TestClient
    from app import create_app

    def fake(request):
        tok = request.headers.get("Authorization", "")
        return {"id": int(tok[-1]), "username": tok[-1], "plan": "free"} if tok.startswith("Bearer u") else None
    monkeypatch.setattr("app.routes.auth.current_user", fake)
    return TestClient(create_app())


def test_n41_013_otro_usuario_no_lee_cancela_ni_confirma(tmp_path, monkeypatch):
    from app.routes import chat_jobs as cj
    A, B = {"Authorization": "Bearer u1"}, {"Authorization": "Bearer u2"}
    with _client_usuarios(tmp_path, monkeypatch) as c:
        job = _job(owner="u:1"); job.update(text="secreto de A", done=True, meta={"m": 1})
        cj._jobs["ja"] = job
        for h in (B, {}):                                              # otro usuario y anónimo
            assert c.get("/api/chat/jobs/ja", headers=h).status_code == 404
            assert c.get("/api/chat/jobs/ja/events", headers=h).status_code == 404
            assert c.post("/api/chat/jobs/ja/ack", headers=h).json() == {"acked": False}
            assert c.delete("/api/chat/jobs/ja", headers=h).json() == {"cancelled": False}
        assert "ja" in cj._jobs and not job.get("cancel_requested")
        r = c.get("/api/chat/jobs/ja", headers=A, params={"since": 0}).json()
        assert r["delta"] == "secreto de A"
        assert c.post("/api/chat/jobs/ja/ack", headers=A).json() == {"acked": True} and "ja" not in cj._jobs


def test_n41_013_start_registra_owner(tmp_path, monkeypatch):
    from app.routes import chat_jobs as cj
    _patch(monkeypatch, [TXT, FIN])
    with _client_usuarios(tmp_path, monkeypatch) as c:
        jid = c.post("/api/chat/jobs", headers={"Authorization": "Bearer u1"}, json={"prompt": "hola"}).json()["job_id"]
        assert cj._jobs[jid]["owner"] == "u:1"
        assert c.get(f"/api/chat/jobs/{jid}", headers={"Authorization": "Bearer u2"}).status_code == 404


# ── N41-014 ────────────────────────────────────────────────────────────────────────────────────
class _Tarea:
    def __init__(self, hecha=False): self._h, self.canceladas = hecha, 0
    def done(self): return self._h
    def cancel(self): self.canceladas += 1


def test_n41_014_ack_de_job_activo_409_y_no_se_descarta(tmp_path, monkeypatch):
    from app.routes import chat_jobs as cj
    with _client_usuarios(tmp_path, monkeypatch) as c:
        job = _job(); job["task"] = _Tarea(); cj._jobs["act"] = job
        r = c.post("/api/chat/jobs/act/ack")
        assert r.status_code == 409 and r.json()["reason"] == "active" and "act" in cj._jobs


def test_n41_014_ack_con_cursor_y_offset(tmp_path, monkeypatch):
    from app.routes import chat_jobs as cj
    with _client_usuarios(tmp_path, monkeypatch) as c:
        job = _job()                                                  # ya trae run.started (seq 1)
        cj._emit(job, "message.delta", text="hola"); cj._emit(job, "run.completed")
        job.update(text="hola", done=True); cj._jobs["fin"] = job
        assert c.post("/api/chat/jobs/fin/ack", params={"offset": 2}).status_code == 409        # texto sin entregar
        assert c.post("/api/chat/jobs/fin/ack", params={"offset": 4, "cursor": 1}).status_code == 409   # eventos sin entregar
        assert "fin" in cj._jobs
        assert c.post("/api/chat/jobs/fin/ack", params={"offset": 4, "cursor": 3}).json() == {"acked": True}


def test_n41_014_cancel_solicitado_vs_confirmado(tmp_path, monkeypatch):
    from app.routes import chat_jobs as cj
    with _client_usuarios(tmp_path, monkeypatch) as c:
        viva = _job(); viva["task"] = _Tarea(); cj._jobs["v"] = viva
        assert c.delete("/api/chat/jobs/v").json() == {"cancelled": True, "confirmed": False}
        assert viva["task"].canceladas == 1 and viva["cancel_requested"] and "v" in cj._jobs     # sigue consultable
        muerta = _job(); muerta["task"] = _Tarea(hecha=True); cj._jobs["m"] = muerta
        assert c.delete("/api/chat/jobs/m").json() == {"cancelled": True, "confirmed": True} and "m" not in cj._jobs


# ── N41-015 ────────────────────────────────────────────────────────────────────────────────────
def _delta(seq, texto):
    return {"run_id": "r", "seq": seq, "type": "message.delta", "payload": {"text": texto}}


def test_n41_015_evento_enorme_se_trunca():
    b = EventBuffer("r", max_event_bytes=4096)
    b.push(_delta(1, "x" * 5_000_000))
    e = b.events[0]
    assert e["truncated"] is True and len(json.dumps(e).encode()) <= 4096


def test_n41_015_muchos_deltas_acotan_bytes_retenidos():
    b = EventBuffer("r", max_bytes=50_000, max_event_bytes=4096)
    for i in range(1, 2001):
        b.push(_delta(i, "y" * 1000))
    assert b._bytes <= 50_000 + 4096 and len(b.events) < 100
    s, cur = b.since(0)["snapshot"], b.since(0)["cursor"]
    assert s is not None and cur == 2000                              # resync por snapshot, sin perder el cursor


def test_n41_015_texto_de_estado_acotado():
    s = empty_state("r")
    for i in range(1, 12):
        reduce(s, _delta(i, "z" * 200_000))
    assert len(s["text"]) == MAX_STATE_TEXT and s["text_truncated"] is True


def test_n41_015_job_tope_de_texto_incompleto_con_parcial(monkeypatch):
    from app.routes import chat_jobs as cj
    monkeypatch.setattr(cj, "MAX_JOB_TEXT", 10)
    _patch(monkeypatch, [_d({"content": "12345", "is_final": False}), _d({"content": "6789012345", "is_final": False}), FIN])
    job = _job(); _correr(job)
    assert job["text"] == "12345" and job["truncated"] is True and job["error"]["incomplete"] is True
    assert "run.completed" not in _tipos(job)


def test_n41_015_linea_enorme_y_delta_repartido(monkeypatch):
    from app.routes import chat_jobs as cj
    monkeypatch.setattr(cj, "MAX_LINE_CHARS", 100)
    _patch(monkeypatch, ["data: " + "x" * 500])
    job = _job(); _correr(job)
    assert job["error"]["truncated"] is True and job["text"] == ""
    monkeypatch.setattr(cj, "MAX_LINE_CHARS", 1_000_000)
    _patch(monkeypatch, [_d({"content": "a" * 20_000, "is_final": False}), FIN])
    job = _job(); _correr(job)
    deltas = [e["payload"]["text"] for e in job["buffer"].events if e["type"] == "message.delta"]
    assert "".join(deltas) == "a" * 20_000 and max(map(len, deltas)) <= cj.DELTA_EVENT_CHARS   # sin pérdida


def test_v2_har03_cola_acotada_no_pierde_approval_ni_terminal():
    """Backpressure por bytes: lo antiguo pasa al estado base; approvals, error y terminal siguen en el snapshot."""
    b = EventBuffer("r", max_bytes=20_000, max_event_bytes=4096)
    b.push({"run_id": "r", "seq": 1, "type": "run.started", "payload": {"kind": "chat"}})
    b.push({"run_id": "r", "seq": 2, "type": "approval.required", "payload": {"approval_id": "a1", "action": "write"}})
    for i in range(3, 503):
        b.push(_delta(i, "w" * 500))
    b.push({"run_id": "r", "seq": 503, "type": "run.failed", "payload": {"code": "interrupted", "message": "corte"}})
    assert b._bytes <= 20_000 + 4096
    st = b.state()
    assert "a1" in st["approvals"] and st["status"] == "failed" and st["error"]["code"] == "interrupted"
    assert b.since(0)["snapshot"] is not None                      # cliente lento: resincroniza por snapshot



def test_sondeo_separa_pensamiento_y_progreso_del_texto(monkeypatch):
    from app.routes import chat_jobs as cj

    def fragment(**meta):
        return _d({"content": "", "is_final": False, "metadata": meta})

    _patch(monkeypatch, [fragment(phase="thinking"),
                         fragment(thinking_delta="Primero "),
                         fragment(thinking_delta="compruebo."),
                         fragment(stage="progress", done=1, total=2),
                         TXT, FIN])
    job = _job()
    _correr(job)
    monkeypatch.setattr(cj, "_own", lambda *args: job)
    response = asyncio.run(cj.poll("jx", _Req(), cursor=0, thinking_since=8))
    payload = json.loads(response.body)
    assert payload["delta"] == "Hola"
    assert payload["thinking_delta"] == "compruebo."
    assert payload["thinking_offset"] == len("Primero compruebo.")
    assert payload["progress"] == {"done": 1, "total": 2}
    assert "compruebo" not in json.dumps(job["buffer"].events)
