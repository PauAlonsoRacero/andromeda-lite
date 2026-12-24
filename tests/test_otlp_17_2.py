"""17.2 — OTLP opt-in: sin endpoint no sale nada; con él, atributos gen_ai y sin cuerpos; incógnito bloquea."""
import asyncio

import httpx

from app.eventlog import otlp
from app.eventlog.store import EventLog


def _log(tmp_path):
    log = EventLog(tmp_path / "e.db")
    log.append("conv1", "tool_call_finished", {"name": "read_file", "ok": True, "ms": 20, "result": "SECRETO"}, run_id="r1")
    log.append("conv1", "tool_call_finished", {"name": "fetch_url", "ok": False, "ms": 90}, run_id="r1")
    log.append("conv1", "state_change", {"state": "done", "rounds": 3, "malformed": 1}, run_id="r1")
    log.flush()
    return log


def _client(seen):
    return httpx.AsyncClient(transport=httpx.MockTransport(lambda r: (seen.append(r), httpx.Response(200))[1]))


def test_apagado_por_defecto_no_conecta(tmp_path, monkeypatch):
    monkeypatch.delenv("ANDROMEDA_OTLP_ENDPOINT", raising=False)
    seen = []
    assert asyncio.run(otlp.export_run(_log(tmp_path), "conv1", "r1", client=_client(seen))) is False and seen == []


def test_con_opt_in_envia_atributos_genai_sin_contenido(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_OTLP_ENDPOINT", "http://127.0.0.1:4318/")
    seen = []
    assert asyncio.run(otlp.export_run(_log(tmp_path), "conv1", "r1", "qwen3:8b", client=_client(seen))) is True
    assert str(seen[0].url) == "http://127.0.0.1:4318/v1/traces"
    body = seen[0].content.decode()
    assert "invoke_agent" in body and "execute_tool read_file" in body and "gen_ai.conversation.id" in body and "gen_ai.request.model" in body
    assert "SECRETO" not in body and "path" not in body.lower().replace("parentspanid", "")


def test_incognito_bloquea(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_OTLP_ENDPOINT", "http://127.0.0.1:4318")
    seen = []
    assert asyncio.run(otlp.export_run(_log(tmp_path), "conv1", "r1", incognito=True, client=_client(seen))) is False and seen == []


def test_endpoint_invalido_o_fallo_no_lanza(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_OTLP_ENDPOINT", "ftp://x")
    assert otlp.endpoint() == ""
    monkeypatch.setenv("ANDROMEDA_OTLP_ENDPOINT", "http://127.0.0.1:1")
    boom = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: (_ for _ in ()).throw(httpx.ConnectError("x"))))
    assert asyncio.run(otlp.export_run(_log(tmp_path), "conv1", "r1", client=boom)) is False
