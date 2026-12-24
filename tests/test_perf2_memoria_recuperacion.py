"""PERF-2/MEM: la información correcta de la memoria llega al prompt (lógica, sin modelos).

Fallos medidos con el banco de memoria (eval/memory_set.jsonl, lector simulado determinista):
  · el recorte por presupuesto (5 % de num_ctx) tiraba el bloque de recuerdos entero o se quedaba con los más ANTIGUOS:
    con num_ctx 4096 el hecho de un salto llegaba al prompt en el 0 % de los casos (8192: 65 %);
  · la raíz de 6 letras separaba «vivo»/«vivía», «live»/«lived»: 0 resultados en las 26 preguntas temporales;
  · las stopwords con tilde («qué», «és», «sóc», «això») no se quitaban (los tokens ya llegan sin tilde);
  · los nombres con letras catalanas («Mònica», «Àngels») no servían para el segundo salto.
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]


def _run(c):
    return asyncio.run(c)


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DIAGNOSTICS", "0")
    from app.memory.store import SemanticMemoryStore
    s = SemanticMemoryStore(db_path=str(tmp_path / "m.db"), ollama_url="http://127.0.0.1:1")

    async def sin_vectores(texts, kind="document"):
        return [None] * len(texts)
    s.embed.embed_batch = sin_vectores
    yield s
    s.close()


def _add(s, textos, t0=1_700_000_000):
    for i, t in enumerate(textos):
        _run(s.add_fact(t, created_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t0 + i * 86400))))


# ── tokenización ──────────────────────────────────────────────────────────────────────────────────────────────────────
def test_stopwords_con_tilde_se_quitan():
    from app.memory import ranking as rk
    assert rk.content_terms("Això és el que sóc, qué demà") == []


@pytest.mark.parametrize("a,b", [("vivo", "vivía"), ("live", "lived"), ("trabajo", "trabajaba"), ("work", "working"),
                                 ("perro", "perros"), ("ciudad", "ciudades")])
def test_flexiones_comparten_raiz(a, b):
    from app.memory import ranking as rk
    assert rk.content_terms(a) == rk.content_terms(b)


def test_palabras_distintas_siguen_distintas():
    from app.memory import ranking as rk
    assert rk.content_terms("casa") != rk.content_terms("casamiento")
    assert rk.content_terms("gato") != rk.content_terms("perro")


def test_pregunta_temporal_encuentra_el_recuerdo(store):
    _add(store, ["Vivo en Lyon", "Trabajo en Aritex", "Vivo en Bolonia"])
    res = _run(store.search("¿En qué ciudad dije primero que vivía?", k=8))
    assert any("Lyon" in r["content"] for r in res)
    _add(store, ["I live in Porto", "I work at Datatec"], t0=1_710_000_000)
    res = _run(store.search("Which city did I first say I lived in?", k=8))
    assert any("Porto" in r["content"] for r in res)     # «live»/«lived»: sin raíz común no encontraba nada


# ── segundo salto y preguntas históricas ──────────────────────────────────────────────────────────────────────────────
def test_entidades_con_letras_catalanas():
    from app.memory import recall as rc
    hits = [{"content": "La meva germana es diu Mònica i viu amb l'Àngels"}]
    assert rc.entidades(hits, "on viu la meva germana?") == ["Mònica", "Àngels"]


def test_historia_en_catalan():
    from app.memory import recall as rc
    assert rc.wants_history("On vivia anteriorment?") and rc.wants_history("Què feia al principi?")


# ── presupuesto: entra lo pertinente, no lo más antiguo ───────────────────────────────────────────────────────────────
def _prompt(store, pregunta, num_ctx):
    from app.core import prompt_builder as pb
    parts = pb.PromptParts(message=pregunta)
    _run(pb.add_memory_async(parts, pregunta, None, store, incognito=False))
    parts.meta["num_ctx"] = num_ctx
    return parts, parts.render()


def test_con_contexto_pequeno_el_hecho_pertinente_sobrevive(store, monkeypatch):
    from app.memory import blocks
    monkeypatch.setattr(blocks, "visibles", lambda *a, **k: [])       # solo la búsqueda: lo que mide este test
    ruido = [f"Me gusta el color número {i} y practico deporte {i} los sábados por la mañana" for i in range(40)]
    _add(store, ruido + ["Mi perro se llama Toby"])                  # el pertinente es el MÁS RECIENTE
    parts, txt = _prompt(store, "¿Cómo se llama mi perro?", 4096)
    assert "Mi perro se llama Toby" in txt
    assert "RECUERDOS RELEVANTES" in txt
    assert parts.meta.get("memory_status") in ("found", "partial")


def test_sin_presupuesto_no_cambia_nada(store):
    _add(store, ["Mi perro se llama Toby", "Vivo en Lyon"])
    from app.core import prompt_builder as pb
    parts = pb.PromptParts(message="¿Cómo se llama mi perro?")
    _run(pb.add_memory_async(parts, "¿Cómo se llama mi perro?", None, store, incognito=False))
    antes = parts.memory
    parts.render()
    assert parts.memory == antes


def test_banco_de_memoria_recall_en_el_prompt_final():
    """Banco P40 completo (130 casos) por el camino de producción con num_ctx 4096 y 8192; lector simulado determinista."""
    sys.path.insert(0, str(RAIZ))
    from eval import memory_eval as ME
    from app.core import prompt_builder as pb
    import tempfile

    async def medir():
        ok = {4096: [0, 0], 8192: [0, 0]}
        with tempfile.TemporaryDirectory() as td:
            for c in [x for x in ME.load_set() if x["needs"]]:
                s = await ME._store(Path(td), c)
                try:
                    for n in ok:
                        parts = pb.PromptParts(message=c["q"])
                        await pb.add_memory_async(parts, c["q"], None, s, incognito=False)
                        parts.meta["num_ctx"] = n
                        txt = parts.render()
                        ok[n][0] += 1
                        ok[n][1] += all(ME._dentro(x, txt) for x in c["needs"])
                finally:
                    s.close()
        return {n: v[1] / v[0] for n, v in ok.items()}
    r = _run(medir())
    assert r[8192] >= 0.95, r          # antes: 0,74
    assert r[4096] >= 0.70, r          # antes: 0,10
