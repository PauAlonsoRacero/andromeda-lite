"""Lote B4: si single_model.ensure falla, queda una advertencia y un contador visible; el chat sigue."""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from app.inference import single_model as sm
from app.observability import diagnostics as diag

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def limpio(monkeypatch):
    monkeypatch.setattr(diag, "_enabled", True)
    diag.clear()
    sm.reset_failures()
    yield
    sm.reset_failures()


def test_los_tres_sitios_ya_no_tienen_except_pass_alrededor_de_ensure():
    for ruta in ("backend/app/harness/chat_stream.py", "backend/app/execution/specialists.py"):
        src = (ROOT / ruta).read_text(encoding="utf-8")
        assert "_sm.ensure(" not in src, f"{ruta}: usa ensure_logged"
        assert "ensure_logged(" in src


def test_ensure_logged_registra_advertencia_y_cuenta(monkeypatch):
    async def roto(base, model, **kw):
        raise RuntimeError("ollama caído")
    monkeypatch.setattr(sm, "ensure", roto)
    r = asyncio.run(sm.ensure_logged("http://x", "m:1", donde="chat"))
    assert r == []                                                   # no lanza: el chat sigue
    avisos = [e for e in diag.get_events(category="modelos") if e["level"] == "warn"]
    assert len(avisos) == 1 and "ollama caído" in avisos[0]["detail"] and avisos[0]["data"]["donde"] == "chat"
    st = sm.failure_stats()
    assert st["count"] == 1 and st["last"]["modelo"] == "m:1" and "ollama caído" in st["last"]["error"]


def test_el_contador_sube_con_cada_fallo(monkeypatch):
    async def roto(base, model, **kw):
        raise ValueError("x")
    monkeypatch.setattr(sm, "ensure", roto)
    for _ in range(3):
        asyncio.run(sm.ensure_logged("http://x", "m:1", donde="chat"))
    assert sm.failure_stats()["count"] == 3


def test_ensure_no_traga_en_silencio_la_descarga_fallida(monkeypatch):
    """Si no se pudo descargar el otro LLM quedan dos cargados: eso se cuenta y se avisa."""
    async def cargado(base):
        return {"llms": [{"nombre": "otro:7b"}], "embeddings": []}

    class S:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, *a, **k):
            raise ConnectionError("sin respuesta")
    from app.inference import ollama_http
    monkeypatch.setenv("ANDROMEDA_SINGLE_MODEL", "1")
    monkeypatch.setattr(sm, "loaded", cargado)
    monkeypatch.setattr(ollama_http, "session", lambda: S())
    sm._last_ok.clear()
    r = asyncio.run(sm.ensure("http://x", "m:1", force=True))
    assert r == []
    assert sm.failure_stats()["count"] == 1
    assert any(e["level"] == "warn" and e["data"]["modelo"] == "otro:7b" for e in diag.get_events(category="modelos"))


def test_el_estado_del_registro_expone_el_contador(monkeypatch):
    import json
    from app.routes import diagnostics as rd
    sm._note_failure("chat", "m:1", RuntimeError("boom"))
    datos = json.loads(asyncio.run(rd.get_state()).body)
    assert datos["un_solo_llm_fallos"]["count"] == 1

