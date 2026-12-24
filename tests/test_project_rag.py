"""§4.3-10 — RAG híbrido para proyectos: troceado estructural, BM25 + coseno con RRF, caché de vectores, sin RAG si cabe."""
import asyncio
from array import array

import pytest

from app.core import project_rag as pr
from app.core import projects as pj
from app.memory import embeddings as emb


def run(c):
    return asyncio.run(c)


MD = "# Intro\nTexto general del proyecto.\n\n## Instalación\nUsa pip install -r requirements.txt y luego arranca.\n\n## Facturación\nLas facturas se emiten el día 5 de cada mes.\n"
PY = "import os\n\ndef calcular_iva(x):\n    return x * 0.21\n\nclass Cliente:\n    def __init__(self, nombre):\n        self.nombre = nombre\n"


def test_troceado_por_estructura_conserva_titulos_y_lineas():
    ch = pr.split_chunks("guia.md", MD)
    assert [c.title for c in ch] == ["§ Intro", "§ Instalación", "§ Facturación"]
    assert ch[2].start == 7 and "facturas" in ch[2].text
    py = pr.split_chunks("fin.py", PY)
    assert any("calcular_iva" in c.title for c in py) and any("Cliente" in c.title for c in py)


def test_un_bloque_enorme_se_parte_en_fragmentos_acotados():
    ch = pr.split_chunks("log.txt", "\n".join("linea " + "x" * 80 for _ in range(200)))
    assert len(ch) > 5 and all(len(c.text) <= pr.MAX_CHUNK_CHARS + 90 for c in ch)


def test_bm25_encuentra_el_fragmento_y_no_inventa_si_no_hay_coincidencia():
    ch = pr.split_chunks("guia.md", MD)
    top = pr.hybrid_rank(ch, "¿cuándo se emiten las facturas?")
    assert top and "facturas" in ch[top[0]].text
    assert pr.hybrid_rank(ch, "zzzz qqqq") == []


def test_el_coseno_rescata_lo_que_el_texto_no_comparte():
    ch = [pr.Chunk("a.md", "", "gatos y perros domésticos", 1, 1), pr.Chunk("b.md", "", "motores de combustión", 1, 1)]
    q = array("f", [1.0, 0.0])
    vecs = [array("f", [0.0, 1.0]), array("f", [0.99, 0.14])]
    assert pr.hybrid_rank(ch, "vehículos", q, vecs) == [1]            # cero palabras en común; gana por significado
    assert pr.hybrid_rank(ch, "vehículos") == []                      # sin vectores no hay nada que devolver


class FakeEmbed:
    """Cliente falso: el vector depende de si el texto habla de 'coche' (eje 0) o de otra cosa (eje 1)."""
    model = "nomic-embed-text"

    def __init__(self):
        self.llamadas = []

    def available(self):
        return True

    async def embed_one(self, t, kind="document"):
        return (await self.embed_batch([t], kind))[0]

    async def embed_batch(self, ts, kind="document"):
        self.llamadas.append(len(ts))
        return [emb.normalize([1.0, 0.0]) if ("coche" in t or "vehículo" in t) else emb.normalize([0.0, 1.0]) for t in ts]


def test_embeddings_con_cache_y_tope_progresivo(tmp_path, monkeypatch):
    monkeypatch.setattr(pr, "MAX_NEW_EMBEDS", 2)
    cache = pr.VectorCache(tmp_path / "v.db")
    ch = [pr.Chunk("a.md", "", "el coche arranca", 1, 1), pr.Chunk("b.md", "", "la receta lleva sal", 1, 1),
          pr.Chunk("c.md", "", "otro texto cualquiera", 1, 1)]
    fe = FakeEmbed()
    idx, info = run(pr.rank_with_embeddings(ch, "vehículo", fe, cache))
    assert info["embeddings"] and info["new"] == 2 and idx == [0]      # tope: 2 fragmentos nuevos por consulta
    idx2, info2 = run(pr.rank_with_embeddings(ch, "vehículo", fe, cache))
    assert info2["cached"] == 2 and info2["new"] == 1                  # el resto entra progresivamente
    assert run(pr.rank_with_embeddings(ch, "vehículo", fe, cache))[1]["new"] == 0


def test_sin_ollama_cae_a_bm25(tmp_path):
    class Caido(FakeEmbed):
        def available(self):
            return False
    ch = pr.split_chunks("guia.md", MD)
    idx, info = run(pr.rank_with_embeddings(ch, "facturas", Caido(), pr.VectorCache(tmp_path / "v.db")))
    assert not info["embeddings"] and idx and "facturas" in ch[idx[0]].text


# ── integración con build_context ───────────────────────────────────────────
def _proyecto(tmp_path, monkeypatch, grande):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    pj.save_file("proj-1234", "guia.md", MD.encode())
    if grande:
        for i in range(12):
            pj.save_file("proj-1234", f"relleno{i}.md", (f"# Sección {i}\n" + "palabra sin interés alguno " * 120).encode())


def test_si_cabe_entero_no_hay_rag(tmp_path, monkeypatch):
    _proyecto(tmp_path, monkeypatch, grande=False)
    ctx = pj.build_context("proj-1234", "P", "", "hola")
    assert "contenido de «guia.md»" in ctx and "fragmento" not in ctx


def test_si_no_cabe_entran_solo_los_fragmentos_relevantes(tmp_path, monkeypatch):
    _proyecto(tmp_path, monkeypatch, grande=True)
    ctx = pj.build_context("proj-1234", "P", "", "¿cuándo se emiten las facturas?", max_chars=3000)
    assert "fragmento «guia.md» § Facturación" in ctx and "día 5 de cada mes" in ctx
    assert "relleno3.md" in ctx.split("ARCHIVOS DEL PROYECTO")[1].split("--- fragmento")[0]      # el árbol sigue listado
    assert ctx.count("--- fragmento") <= pr.MAX_FRAGMENTS and "palabra sin interés" not in ctx


def test_si_nada_coincide_lo_dice_en_vez_de_volcar_archivos(tmp_path, monkeypatch):
    _proyecto(tmp_path, monkeypatch, grande=True)
    ctx = pj.build_context("proj-1234", "P", "", "zzzz qqqq", max_chars=3000)
    assert "Ningún archivo del proyecto coincide" in ctx and "palabra sin interés" not in ctx


def test_add_project_usa_embeddings_cuando_los_hay(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from app.core import prompt_builder as pb
    _proyecto(tmp_path, monkeypatch, grande=True)
    pj.save_file("proj-1234", "motor.md", ("# Motor\nEl vehículo usa un propulsor térmico.\n").encode())
    store = SimpleNamespace(embed=FakeEmbed())
    monkeypatch.setattr(pj, "build_context", pj.build_context)
    req = SimpleNamespace(project_id="proj-1234", project_name="P", project_instructions="", incognito=False,
                          prompt="háblame del coche")
    parts = pb.PromptParts(message=req.prompt)
    monkeypatch.setattr(pr, "COSINE_MIN", 0.45)
    # forzamos que no quepa: el tope de 14.000 se cumple con el relleno
    assert run(pb.add_project(parts, req, store))
    assert "motor.md" in parts.documents and "propulsor térmico" in parts.documents      # sin la palabra «coche» en el texto


def test_fragmento_corto_trae_a_sus_vecinos_del_mismo_archivo():
    ch = [pr.Chunk("a.md", "", "uno " * 200, 1, 5), pr.Chunk("a.md", "", "dato clave corto", 6, 6), pr.Chunk("a.md", "", "tres " * 200, 7, 9),
          pr.Chunk("b.md", "", "otro archivo", 1, 1)]
    assert pr.with_neighbors(ch, [1]) == [0, 1, 2]
    assert pr.with_neighbors(ch, [3]) == [3]                                  # no cruza de archivo
    assert pr.with_neighbors(ch, [0]) == [0]                                  # largo: sin vecinos
    assert pr.with_neighbors(ch, [1, 0]) == [0, 1, 2]                         # sin repetidos
