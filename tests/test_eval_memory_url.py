"""El eval de memoria en modo `ollama` debe apuntar al Ollama real (antes estaba clavado a 127.0.0.1:1)."""
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location("eval_memory_run", ROOT / "eval" / "memory" / "run.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["eval_memory_run"] = m
    spec.loader.exec_module(m)
    return m


def test_modo_ollama_usa_la_url_y_el_modelo_pedidos(monkeypatch):
    import asyncio

    from app.memory import store as st
    visto = {}
    real = st.SemanticMemoryStore

    class Espia(real):
        def __init__(self, db_path, ollama_url="x", embed_model=None):
            visto["url"], visto["model"] = ollama_url, embed_model
            super().__init__(db_path=db_path, ollama_url=ollama_url, embed_model=embed_model)
    monkeypatch.setattr(st, "SemanticMemoryStore", Espia)
    m = _load()
    monkeypatch.setattr(m, "load_cases", lambda: [{"id": "c", "skill": "x", "memories": [], "query": "q", "expect": [], "as_of": "2026-01-01"}])
    async def fake_run_case(make, case, mode, k):
        make(Path("/tmp/x.db"))
        return []
    monkeypatch.setattr(m, "run_case", fake_run_case)
    asyncio.run(m.main_async("ollama", 3, "t", "http://127.0.0.1:11434", "nomic-embed-text"))
    assert visto["url"] == "http://127.0.0.1:11434" and visto["model"] == "nomic-embed-text"
    asyncio.run(m.main_async("hash", 3, "t", "http://127.0.0.1:11434", None))
    assert visto["url"] == "http://127.0.0.1:1"
