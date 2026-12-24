"""Ola 5 (I/O): chats sin pérdida de datos ni rehash total, EventLog persistente con retención, AuditChain con cola en caché,
caché semántica incremental, RAG diferido y runs con recorte/tope. Mediciones en la auditoría del 3-dic (R4, R7-R9, R11)."""
from __future__ import annotations

import asyncio
import json
import os
import random
import time

from app.chats.store import CHAT_MIGRATIONS, ChatStore
from app.migrations.runner import run_migrations


def _conv(i, n=3, txt="hola"):
    return {"id": f"c{i}", "title": f"t{i}", "createdAt": "2026-01-01", "updatedAt": "2026-01-01",
            "messages": [{"id": f"m{j}", "role": "user" if j % 2 == 0 else "assistant", "content": f"{txt} {j}"} for j in range(n)]}


def _store(tmp_path):
    db = tmp_path / "chats.db"
    run_migrations(db, CHAT_MIGRATIONS, backup_root=tmp_path / "bk")
    return ChatStore(db)


def test_replace_all_sin_prune_no_borra_lo_no_enviado(tmp_path):
    s = _store(tmp_path)
    s.replace_all([_conv(1), _conv(2), _conv(3)])
    s.replace_all([_conv(1)], prune=False)
    assert {c["id"] for c in s.list_conversations()} == {"c1", "c2", "c3"}
    s.replace_all([_conv(1)])                      # contrato histórico: prune explícito por defecto en el almacén
    assert [c["id"] for c in s.list_conversations()] == ["c1"]


def test_huella_detecta_cambio_en_mensaje_intermedio_y_salta_lo_igual(tmp_path):
    s = _store(tmp_path)
    cs = [_conv(1, 5), _conv(2, 5)]
    s.replace_all(cs)
    s.replace_all(cs)                              # idéntico: no debe fallar ni duplicar
    cs[0]["messages"][2]["content"] = "hola 2"[:-1] + "9"        # misma longitud, mismo updatedAt
    s.replace_all(cs)
    assert s.get("c1")["messages"][2]["content"] == "hola 9"
    cs[1]["messages"][1]["metadata"] = {"feedback": "up"}
    s.replace_all(cs)
    assert s.get("c2")["messages"][1]["metadata"] == {"feedback": "up"}
    s.delete("c1")                                 # tras borrar, un guardado idéntico vuelve a insertar
    s.replace_all(cs, prune=False)
    assert s.get("c1") is not None


def test_uistate_put_no_borra_salvo_prune(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from fastapi.testclient import TestClient

    from app import create_app
    with TestClient(create_app()) as c:
        k = "/api/uistate/andromeda_conversations"
        assert c.put(k, json={"value": [_conv(1), _conv(2)]}).status_code == 200
        assert c.put(k, json={"value": [_conv(1)]}).status_code == 200
        assert {x["id"] for x in c.get(k).json()["value"]} == {"c1", "c2"}
        assert c.put(f"{k}?prune=true", json={"value": [_conv(1)]}).json()["pruned"] is True
        assert [x["id"] for x in c.get(k).json()["value"]] == ["c1"]
        assert c.put("/api/chats/c9", json=_conv(9)).status_code == 200      # guardado incremental por chat
        assert c.delete("/api/chats/c9").status_code == 200


def test_eventlog_conexion_persistente_y_retencion(tmp_path, monkeypatch):
    from app.eventlog.store import EventLog
    lg = EventLog(tmp_path / "e.db")
    for i in range(50):
        lg.append("s", "llm_call", {"i": i})
    lg.append("viejo", "llm_call", {})
    lg._wconn().execute("UPDATE events SET ts=ts-90*86400 WHERE session_id='viejo'")
    lg._wconn().commit()
    monkeypatch.setenv("ANDROMEDA_EVENTLOG_RETENTION_DAYS", "30")
    assert lg.enforce_retention() == 1
    assert len(lg.events("s")) == 50 and lg.events("viejo") == []
    assert lg.purge("s") == 50
    lg.close()
    lg.close()                                     # idempotente
    assert EventLog(tmp_path / "e.db").events("s") == []


def test_eventlog_concurrente_sigue_ordenado(tmp_path):
    import threading

    from app.eventlog.store import EventLog
    lg = EventLog(tmp_path / "e.db")
    hs = [threading.Thread(target=lambda: [lg.append("s", "llm_call", {}) for _ in range(100)]) for _ in range(5)]
    [h.start() for h in hs]
    [h.join() for h in hs]
    assert [e["seq"] for e in lg.events("s", limit=1000)] == list(range(1, 501))
    lg.close()


def test_auditchain_usa_cola_y_verifica(tmp_path):
    from app.observability import audit_chain as m
    for i in range(30):
        m.AuditChain(tmp_path).append({"i": i})
    m._TAILS.clear()                               # sin caché: lee solo la cola del fichero
    r = m.AuditChain(tmp_path).append({"i": 30})
    assert r["n"] == 31 and m.AuditChain(tmp_path).verify() == {"ok": True, "records": 31}


def test_memoria_cache_incremental_y_purga_sin_restos(tmp_path):
    from app.memory.store import SemanticMemoryStore
    from app.memory.vector_index import purge_expired
    st = SemanticMemoryStore(str(tmp_path / "m.db"), ollama_url="http://127.0.0.1:9")

    def w(texto, **k):
        return st._write_fact(texto, [random.random() for _ in range(16)], "new", None, "chat", "general", 0.5, "user", None, None,
                              None, None, 0.5, "t", **k)
    a = w("la casa azul de Pau")
    ca = st._load()
    assert [r.id for r in ca["rows"]] == [a]
    gen = st._gen
    b = w("zzsecretounico caducado", expires_at="2000-01-01T00:00:00Z")
    assert st._cache is ca and st._gen == gen + 1 and {r.id for r in ca["rows"]} == {a, b}     # incremental: misma caché
    assert asyncio.run(purge_expired(st)) == 1
    assert {r.id for r in st._load()["rows"]} == {a}
    for f in tmp_path.glob("m.db*"):
        assert b"zzsecretounico" not in f.read_bytes(), f.name


def test_rag_escritura_diferida_y_flush(tmp_path, monkeypatch):
    from app.rag.bm25 import BM25Index
    monkeypatch.setenv("ANDROMEDA_RAG_FLUSH_S", "30")
    p = tmp_path / "rag.json"
    ix = BM25Index(p)
    for i in range(5):
        ix.add_document(f"d{i}", f"documento numero {i} sobre gatos y perros")
    assert len(json.loads(p.read_text())["chunks"]) == 1      # solo el primero se escribió: no se reescribe el JSON entero por documento
    ix.flush()
    assert len(json.loads(p.read_text())["chunks"]) == 5
    assert BM25Index(p).query("gatos")


def test_runs_recorta_texto_largo_y_respeta_tope(tmp_path, monkeypatch):
    from app.core.runs.events import RunEvent
    from app.core.runs.store import RunStore
    monkeypatch.setenv("ANDROMEDA_RUNS_MAX_TEXT", "100")
    st = RunStore(tmp_path / "runs.db")
    assert st.start("r1", project_id=None, kind="chat")
    st.record(RunEvent("r1", 1, "tool.finished", {"tool": "x", "ok": True, "result_preview": "a" * 5000}))
    assert len(st.events("r1")[0]["payload"]["result_preview"]) <= 101
    monkeypatch.setenv("ANDROMEDA_RUNS_MAX_MB", "0.000001")
    st.start("r2", project_id=None, kind="chat")
    st.finish_run("r1", "completed")
    assert st.enforce_retention() >= 1 and st.get("r1") is None


def test_append_con_retencion_vencida_no_se_interbloquea(tmp_path):
    """R2-calidad: `append` llama a `enforce_retention` con el cerrojo tomado; con un Lock no reentrante la primera escritura tras
    RETENTION_CHECK_EVERY_S colgaba el hilo y el cierre."""
    import threading
    import time as _t
    from app.eventlog.store import EventLog
    from app.eventlog.types import LLM_CALL
    log = EventLog(tmp_path / "events.db")
    log._last_retention = _t.monotonic() - 10_000
    fin = threading.Event()

    def escribir():
        log.append("s1", LLM_CALL, {"x": 1})
        fin.set()
    threading.Thread(target=escribir, daemon=True).start()
    assert fin.wait(5), "append quedó bloqueado (interbloqueo del cerrojo de retención)"
    log.close()
