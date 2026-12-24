"""F50 — modelos «decision»/embeddings fuera del selector y aviso de espacio en disco."""
import asyncio

from app.agent.capabilities import ModelCaps, filter_chat_models, parse_show


def run(c):
    return asyncio.run(c)


def test_chat_capable_segun_capacidades():
    assert parse_show({"capabilities": ["completion", "tools"]}).chat_capable
    assert parse_show({"capabilities": ["completion", "vision"]}).chat_capable
    assert not parse_show({"capabilities": ["decision"]}).chat_capable          # Ollama ≥ 0.35.1
    assert not parse_show({"capabilities": ["embedding"]}).chat_capable
    assert ModelCaps().chat_capable and parse_show({}).chat_capable             # sin información: no se esconde nada


def test_filtra_decision_y_conserva_ante_errores():
    datos = {"chat:8b": {"capabilities": ["completion", "tools"]}, "dec:1b": {"capabilities": ["decision"]},
             "emb:1b": {"capabilities": ["embedding"]}}

    async def fetch(url, name):
        if name == "roto:1b":
            raise RuntimeError("500")
        return datos[name]
    from app.agent import capabilities as cp
    cp.clear_cache()
    out = run(filter_chat_models("http://x", ["chat:8b", "dec:1b", "emb:1b", "roto:1b"], fetch))
    assert out == ["chat:8b", "roto:1b"]
    cp.clear_cache()


def test_diagnostico_incluye_espacio_libre(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    from app.routes import diagnostics as d
    r = d._disco()
    assert r["datos_andromeda"]["libre_gb"] > 0
    import shutil
    monkeypatch.setattr(shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(100 * 1024 ** 3, 98 * 1024 ** 3, 2 * 1024 ** 3))
    assert "duplicar archivos" in d._disco()["datos_andromeda"]["aviso"]
