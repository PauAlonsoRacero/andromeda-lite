"""1.4 §9.3 — búsqueda híbrida: conjunto dorado con hit@5 y MRR, y el reranker léxico opt-in.

Honestidad: el corpus es pequeño y en español, escrito por nosotros; sirve como red de seguridad de regresiones, no
como prueba de calidad en proyectos reales ni con embeddings reales (aquí el «embedder» es una simulación determinista)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "data"))
import golden_search as g  # noqa: E402
from app.core import project_rag as pr  # noqa: E402
from app.core.rerank import rerank  # noqa: E402
from app.core.search_eval import evaluate  # noqa: E402
from app.memory import embeddings as emb  # noqa: E402

CHUNKS = [c for path, txt in g.DOCS.items() for c in pr.split_chunks(path, txt)]
TEXTS = [f"{c.path} {c.title} {c.text}" for c in CHUNKS]


def lexico(q):
    return [TEXTS[i] for i in pr.hybrid_rank(CHUNKS, q, k=len(CHUNKS))]


def con_rerank(q):
    base = pr.hybrid_rank(CHUNKS, q, k=len(CHUNKS))
    return [TEXTS[i] for i in rerank(q, TEXTS, base)]


def test_corpus_bien_troceado():
    assert len(CHUNKS) >= 18 and all(c.text.strip() for c in CHUNKS)


def test_bm25_cumple_umbral_en_el_conjunto_dorado():
    r = evaluate(lexico, g.CASES, k=5)
    print(r)
    assert r["hit_at_k"] >= 0.9 and r["mrr"] >= 0.7, r


def test_rerank_no_empeora_y_se_mide():
    a = evaluate(lexico, g.CASES, k=5)
    b = evaluate(con_rerank, g.CASES, k=5)
    print("bm25", a, "rerank", b)
    assert b["hit_at_k"] >= a["hit_at_k"] and b["mrr"] >= a["mrr"] - 0.02, (a, b)


def test_metricas():
    f = lambda q: ["a", "b zzz", "c"]  # noqa: E731
    casos = [{"query": "x", "gold": ["zzz"]}, {"query": "y", "gold": ["nada"]}]
    r = evaluate(f, casos, k=5)
    assert r["hit_at_k"] == 0.5 and r["mrr"] == 0.25 and r["misses"] == ["y"]
    assert evaluate(f, casos, k=1)["hit_at_k"] == 0.0


def test_rerank_respeta_la_cola_y_entradas_pequenas():
    assert rerank("q", ["a"], [0]) == [0]
    orden = list(range(30))
    out = rerank("copia", [f"t{i}" for i in range(30)], orden, top_n=10)
    assert sorted(out) == orden and out[10:] == orden[10:]


def test_rerank_prefiere_terminos_juntos_y_distintos():
    textos = ["copia copia copia copia otra", "la copia de la base se cifra", "otra cosa"]
    # por repetición, BM25 pondría 0 arriba; el reranker premia los dos términos distintos y cerca
    assert rerank("copia base", textos, [0, 1, 2])[0] == 1


# ── semántica simulada ──────────────────────────────────────────────────────
GRUPOS = [{"copias", "volcado", "nocturno", "03:00", "noche"}, {"127.0.0.1", "fuera", "red", "entrar", "equipos"}]


def vec(texto):
    pal = set(texto.lower().replace(".", " ").replace(",", " ").split())
    v = [float(len(pal & gr)) for gr in GRUPOS] + [0.01]
    return emb.normalize(v)


def test_vectores_rescatan_parafrasis_que_bm25_no_encuentra():
    vecs = [vec(t) for t in TEXTS]
    for caso in g.SEMANTIC_CASES:
        bm = [TEXTS[i] for i in pr.hybrid_rank(CHUNKS, caso["query"], k=5)]
        hy = [TEXTS[i] for i in pr.hybrid_rank(CHUNKS, caso["query"], vec(caso["query"]), vecs, k=5)]
        assert evaluate(lambda q: hy, [caso], 5)["hit_at_k"] == 1.0, caso
        print(caso["query"], "bm25:", evaluate(lambda q: bm, [caso], 5)["hit_at_k"])


def test_hybrid_rank_con_rerank_devuelve_los_mismos_fragmentos():
    a = pr.hybrid_rank(CHUNKS, "copia de seguridad", k=len(CHUNKS))
    b = pr.hybrid_rank(CHUNKS, "copia de seguridad", k=len(CHUNKS), rerank=True)
    assert sorted(a) == sorted(b)
    assert pr.hybrid_rank(CHUNKS, "copia de seguridad") == pr.hybrid_rank(CHUNKS, "copia de seguridad", rerank=False)
