"""Lite: un solo LLM cargado; los embeddings no cuentan."""
import asyncio

from app.inference import single_model as sm


def test_is_embedding():
    for n in ("nomic-embed-text:latest", "bge-m3", "embeddinggemma", "qwen3-embedding:0.6b", "mxbai-embed-large"):
        assert sm.is_embedding(n), n
    for n in ("llama3.1:8b", "gemma3:12b", "qwen3:4b"):
        assert not sm.is_embedding(n), n


def test_ensure_descarga_otros_llm_y_respeta_embeddings(monkeypatch):
    llamadas = []

    residentes = ["llama3.1:8b", "gemma3:12b"]

    async def fake_loaded(base):
        return {"llms": [{"nombre": n} for n in residentes], "embeddings": [{"nombre": "nomic-embed-text"}]}

    class _C:
        async def post(self, url, json=None, timeout=None):
            llamadas.append(json)
            residentes.remove(json["model"])           # V2-INF-01: la descarga se verifica con /api/ps, el falso la refleja

    class _S:
        async def __aenter__(self):
            return _C()

        async def __aexit__(self, *a):
            return False

    from app.inference import ollama_http
    monkeypatch.setenv("ANDROMEDA_SINGLE_MODEL", "1")
    monkeypatch.setattr(sm, "loaded", fake_loaded)
    monkeypatch.setattr(ollama_http, "session", lambda: _S())
    sm._last_ok.clear()
    out = asyncio.run(sm.ensure("http://x", "gemma3:12b", force=True))
    assert out == ["llama3.1:8b"]
    assert llamadas == [{"model": "llama3.1:8b", "keep_alive": 0}]
    assert sm.get_active() == "gemma3:12b"


def test_ensure_apagable(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_SINGLE_MODEL", "0")
    assert asyncio.run(sm.ensure("http://x", "a:1b", force=True)) == []


def test_generation_busy_solo_otro_turno_del_mismo_endpoint(monkeypatch):
    async def probe():
        base = "http://localhost:11434"
        async def noop(*args):
            pass
        async def another():
            return sm.generation_busy(base, "uno")
        monkeypatch.setattr(sm, "enabled", lambda: True)
        monkeypatch.setattr(sm, "_ensure_locked", noop)
        assert not sm.generation_busy(base, "uno")
        async with sm.generation_slot(base, "uno"):
            assert not sm.generation_busy(base, "uno")
            assert await asyncio.create_task(another())
            assert not sm.generation_busy("http://localhost:11435", "uno")
        assert not sm.generation_busy(base, "uno")
    asyncio.run(probe())
