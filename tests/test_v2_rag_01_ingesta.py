"""V2-RAG-01 (maestro ver4.2): vectores no finitos, k no positivo, fallback visible y revocación antes de mostrar."""
import asyncio
import types
from array import array

import pytest

from app.core import project_rag as pr
from app.memory import embeddings as emb

NAN = array("f", [float("nan"), 1.0])


def _chunks():
    return [pr.Chunk("a.md", "§ alfa", "alfa zafiro único contenido", 1, 1), pr.Chunk("b.md", "§ beta", "beta rubí otro texto", 1, 1)]


@pytest.mark.parametrize("k", [0, -1, -5])
def test_k_no_positivo_devuelve_vacio(k):
    assert pr.hybrid_rank(_chunks(), "zafiro", k=k) == []


def test_vectores_no_finitos_se_ignoran_en_el_ranking():
    ch = _chunks()
    assert pr.hybrid_rank(ch, "zafiro", array("f", [1.0, 0.0]), [NAN, array("f", [float("inf"), 0.0])]) == [0]     # BM25 manda
    from app.core.rag_tool import DocIndex
    ix = DocIndex(ch, vecs=[NAN, NAN])
    assert ix.search("zafiro", qvec=array("f", [1.0, 0.0]))                      # sin NaN en el orden ni excepciones


class _Cli:
    model = "bge-m3"

    def __init__(self, qv):
        self.qv = qv

    def available(self):
        return True

    async def embed_one(self, t, kind="document"):
        return self.qv

    async def embed_batch(self, texts, kind="document"):
        return [self.qv for _ in texts]


def test_consulta_no_finita_cae_a_bm25_con_motivo_visible(tmp_path):
    cache = pr.VectorCache(tmp_path / "v.db")
    idx, info = asyncio.run(pr.rank_with_embeddings(_chunks(), "zafiro", _Cli(NAN), cache))
    assert idx == [0] and info["embeddings"] is False and info["fallback"] == "consulta_no_finita"
    idx, info = asyncio.run(pr.rank_with_embeddings(_chunks(), "zafiro", types.SimpleNamespace(available=lambda: False), cache))
    assert info["fallback"] == "embeddings_no_disponibles"
    cache.close()


def test_cache_descarta_blobs_no_finitos(tmp_path):
    cache = pr.VectorCache(tmp_path / "v.db")
    cache.put_many([("s1", "x|2|none", NAN.tobytes()), ("s2", "x|2|none", array("f", [1.0, 0.0]).tobytes())])
    got = cache.get_many(["s1", "s2"], "x|2|none")
    assert set(got) == {"s2"}
    cache.close()


def test_revocacion_inmediata_en_search_docs(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    from app.agent import rag_tools
    from app.core import projects as pj
    rag_tools._CACHE.clear()
    pid = "proyecto-prueba-1"
    pj.save_file(pid, "notas/secreto.md", ("# Secreto\nel canario zafiro-777 vive aquí\n" * 3).encode())
    pj.save_file(pid, "notas/otro.md", b"# Otro\ncontenido distinto sobre naranjas y peras\n")
    ctx = types.SimpleNamespace(extra={"project_id": pid})
    assert rag_tools._index(ctx).search("zafiro-777 canario")
    pj.delete_path(pid, "notas/secreto.md")                                       # revocado: no puede seguir saliendo (TTL de 60 s)
    assert rag_tools._index(ctx).search("zafiro-777 canario") == []
    pj.save_file(pid, "notas/secreto.md", b"# Secreto\nel canario zafiro-777 vuelve\n")
    assert rag_tools._index(ctx).search("zafiro-777 canario")
