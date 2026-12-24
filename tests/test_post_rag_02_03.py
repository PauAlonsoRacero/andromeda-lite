"""POST-RAG-02/03 (parte medible sin modelo real): espacios de embeddings no mezclados y evidencia insuficiente como resultado válido."""
import asyncio
from array import array

from app.core import project_rag as pr
from app.core import rag_tool as rt


class Cli:
    def __init__(self, model):
        self.model, self.embedded = model, 0

    def available(self):
        return True

    async def embed_one(self, t, kind="document"):
        return array("f", [1.0, 0.0, 0.0])

    async def embed_batch(self, ts, kind="document"):
        self.embedded += len(ts)
        return [array("f", [1.0, 0.0, 0.0]) for _ in ts]


def test_misma_dimension_con_modelo_distinto_no_reutiliza_vectores(tmp_path):
    c = pr.VectorCache(tmp_path / "v.db")
    try:
        ch = [pr.Chunk("a.md", "", "alfa beta gamma", 1, 1)]
        a, b = Cli("modelo-a"), Cli("modelo-b")
        asyncio.run(pr.rank_with_embeddings(ch, "alfa", a, c, pid="P"))
        asyncio.run(pr.rank_with_embeddings(ch, "alfa", b, c, pid="P"))
        assert a.embedded == 1 and b.embedded == 1            # el espacio de b es otro: se recalcula, no se mezcla
        asyncio.run(pr.rank_with_embeddings(ch, "alfa", a, c, pid="P"))
        assert a.embedded == 1                                # volver al modelo anterior reutiliza lo suyo (rollback)
    finally:
        c.close()


def test_vector_de_otra_dimension_no_entra_en_el_ranking():
    q = array("f", [1.0, 0.0])
    assert pr._cos(q, array("f", [1.0, 0.0, 0.0])) is None


def test_coincidencia_de_palabras_sin_relevancia_devuelve_evidencia_insuficiente():
    idx = rt.DocIndex([pr.Chunk("a.md", "§ cocina", "la receta lleva harina y huevos", 1, 1),
                       pr.Chunk("b.md", "§ red", "configurar el firewall del servidor", 1, 1)])
    assert idx.search("capital de mongolia", k=3) == []   # admitir «no hay base documental» es un resultado correcto
    assert idx.search("la", k=3) == []                    # palabra vacía de contenido: no basta coincidir


def test_conjunto_de_evaluacion_reproducible():
    chunks = [pr.Chunk(f"d{i}.md", "", t, 1, 1) for i, t in enumerate(
        ["instalar el cargador de arranque", "política de copias de seguridad semanal", "rotación de claves de api"])]
    a = [pr.lexical_rank(chunks, "copias de seguridad") for _ in range(3)]
    assert a[0] == a[1] == a[2] and a[0][0][0] == 1
