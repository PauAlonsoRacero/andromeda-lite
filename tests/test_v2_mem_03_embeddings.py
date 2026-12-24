"""V2-MEM-03 (maestro ver4.2): identidad del espacio de embeddings, elección persistida y estable, truncamiento informado,
vectores no finitos rechazados (compartido con RAG)."""
import asyncio
import json
import math
from array import array

import pytest

from app.memory import embeddings as emb, store as S


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.delenv("ANDROMEDA_EMBED_MODEL", raising=False)
    s = S.SemanticMemoryStore(db_path=str(tmp_path / "m.db"), ollama_url="http://127.0.0.1:1")
    yield s
    s.close()


def _instalados(s, nombres, digests=None):
    async def lista():
        s.embed.digests = dict(digests or {})
        return list(nombres)
    s.embed.list_installed = lista


@pytest.mark.parametrize("malo", [[float("nan"), 1.0], [float("inf"), 0.0], [1.0, float("-inf")]])
def test_vectores_no_finitos_no_se_normalizan_ni_se_leen(malo):
    assert emb.normalize(malo) is None and emb.pack(malo) == b""
    blob = array("f", malo).tobytes()
    assert emb.unpack(blob) is None
    assert emb.unpack(emb.pack([3.0, 4.0])) is not None and math.isclose(emb.normalize([3.0, 4.0])[0], 0.6, rel_tol=1e-6)


def test_identidad_completa_y_digest_ausente_es_debil():
    a = emb.identity("bge-m3:latest", 1024)
    assert a["weak"] is True and a["digest"] is None and a["provider"] == "ollama" and a["dim"] == 1024
    assert {"prefix_id", "normalized", "preprocess", "chunk"} <= set(a)
    b = emb.identity("bge-m3:latest", 1024, digest="sha256:abc")
    c = emb.identity("bge-m3:latest", 1024, digest="sha256:def")
    assert b["weak"] is False and b["key"] != c["key"] and b["key"] != a["key"]
    assert emb.identity("bge-m3", 1024, digest="x", chunk="c1")["key"] != emb.identity("bge-m3", 1024, digest="x", chunk="c2")["key"]
    assert emb.scheme_for("bge-m3:latest", 1024) == "bge-m3|1024|none"          # el esquema persistido no cambia (sin reindexado masivo)


def test_truncamiento_informado(store):
    c = store.embed
    assert c.truncated_inputs == 0
    c._text("x" * 2500, "document")
    c._text("corto", "document")
    assert c.truncated_inputs == 1
    assert store.embeddings_status()["truncated_inputs"] == 1


def test_eleccion_automatica_estable_y_persistida(store):
    _instalados(store, ["nomic-embed-text:latest"])
    assert asyncio.run(store.select_model()) == "nomic-embed-text:latest"
    _instalados(store, ["nomic-embed-text:latest", "bge-m3:latest"])           # instalar uno «mejor» NO cambia el espacio solo
    assert asyncio.run(store.select_model()) == "nomic-embed-text:latest"
    assert store.embeddings_status()["suggested"] == "bge-m3:latest"
    _instalados(store, ["bge-m3:latest"])                                       # el persistido ya no está: se reelige
    assert asyncio.run(store.select_model()) == "bge-m3:latest"
    store.embed.model = "otro"
    _instalados(store, ["bge-m3:latest", "nomic-embed-text:latest"])
    assert asyncio.run(store.select_model()) == "bge-m3:latest"                 # persistido sobrevive a un reinicio del cliente


def test_eleccion_forzada_manda_y_se_persiste(store, monkeypatch):
    _instalados(store, ["nomic-embed-text:latest", "bge-m3:latest"])
    assert asyncio.run(store.select_model()) == "bge-m3:latest"
    monkeypatch.setenv("ANDROMEDA_EMBED_MODEL", "nomic-embed-text")
    assert asyncio.run(store.select_model()) == "nomic-embed-text:latest"
    monkeypatch.delenv("ANDROMEDA_EMBED_MODEL")
    assert asyncio.run(store.select_model()) == "nomic-embed-text:latest"       # sigue estable tras quitar el forzado


def test_digest_visible_y_cambio_detectado(store):
    _instalados(store, ["bge-m3:latest"], {"bge-m3:latest": "sha256:aaa"})
    asyncio.run(store.select_model())
    st = store.embeddings_status()
    assert st["identity"]["weak"] is False and st["identity"]["digest"] == "sha256:aaa" and st["digest_changed"] is False
    _instalados(store, ["bge-m3:latest"], {"bge-m3:latest": "sha256:bbb"})      # mismo nombre, otros pesos
    asyncio.run(store.select_model())
    assert store.embeddings_status()["digest_changed"] is True
    _instalados(store, ["bge-m3:latest"], {})
    asyncio.run(store.select_model())
    assert store.embeddings_status()["identity"]["weak"] is True


def test_list_installed_guarda_digests(store, monkeypatch):
    class R:
        def raise_for_status(self): pass
        def json(self): return {"models": [{"name": "bge-m3:latest", "digest": "sha256:zzz"}, {"name": "x"}]}

    class C:
        async def get(self, *a, **k): return R()
    monkeypatch.setattr(emb, "_http", lambda: C())
    assert asyncio.run(store.embed.list_installed()) == ["bge-m3:latest", "x"]
    assert store.embed.digests == {"bge-m3:latest": "sha256:zzz"}
    json.dumps(store.embeddings_status())
