"""AME-021/022/023: señales y umbrales separados, vectorización por lotes con identidad del embedder, reranker acotado."""
import math

import pytest
from app.core import cross_rerank as cr
from app.core import rag_retrieval as rr

DOCS = {
    "a.md": "# Gatos\ngato gato gato negro duerme.\n",
    "b.md": "# Perros\nel perro ladra en el jardin grande.\n",
    "c.md": "# Pajaros\nel canario canta por la manana.\n",
}


def emb_for(vec_by_word, model="m1", dim=3):
    def f(texts):
        out = []
        for t in texts:
            v = [0.0] * dim
            for w, vv in vec_by_word.items():
                if w in t.lower():
                    v = [a + b for a, b in zip(v, vv, strict=True)]
            out.append(v if any(v) else [0.0] * (dim - 1) + [0.01])
        return out
    f.model_id = model
    return f


# ═══ AME-021 ═════════════════════════════════════════════════════════════
def test_solo_vectorial_no_se_elimina_por_umbral_bm25():
    # la consulta no comparte palabras con c.md, pero el embedder la acerca (coseno alto)
    fn = emb_for({"canario": [1, 0, 0], "volatil": [1, 0, 0], "gato": [0, 1, 0], "perro": [0, 0, 1]})
    ret = rr.Retriever(DOCS, embed_fn=fn, min_bm25=1.0)
    out = ret.search("volatil")
    r = next(x for x in out.results if x.path == "c.md")
    assert r.bm25 is None and r.cosine is not None and r.score_kind == "cosine" and r.rrf


def test_umbral_bm25_filtra_lexicos_flojos_y_min_score_no_aplica_a_bm25_sin_reranker():
    ret = rr.Retriever(DOCS, min_score=100.0)           # min_score = umbral del reranker: sin reranker NO afecta a BM25
    assert ret.search("gato").results
    assert not rr.Retriever(DOCS, min_bm25=100.0).search("gato").results


def test_umbral_rerank_aplica_solo_a_rerank_y_conserva_senales():
    pred = lambda pares: [3.0 if "gato" in t else -4.0 for _, t in pares]  # noqa: E731
    ret = rr.Retriever(DOCS, reranker=cr.CrossReranker(pred), min_rerank=0.0, min_bm25=1000.0)
    out = ret.search("gato perro")
    assert [r.path for r in out.results] == ["a.md"] and out.results[0].rerank == 3.0 and out.results[0].bm25 > 0
    ret.rerank_enabled = False                           # sin reranker: manda el umbral léxico, no el del reranker
    assert not ret.search("gato").results


def test_consulta_sin_respuesta_se_abstiene():
    assert rr.Retriever(DOCS, min_bm25=0.1).search("zzzxqv inexistente").results == []


# ═══ AME-022 ═════════════════════════════════════════════════════════════
def test_vectorizacion_por_lotes_y_cache_entre_busquedas():
    docs = {f"d{i}.md": f"# T{i}\ntexto numero {i} unico{i}.\n" for i in range(25)}
    llamadas = []
    base = emb_for({"texto": [1, 0, 0]})

    def fn(ts):
        llamadas.append(len(ts))
        return base(ts)
    fn.model_id = "m1"
    ret = rr.Retriever(docs, embed_fn=fn, embed_batch=10)
    n = len(ret.chunks)
    ret.search("texto")
    assert llamadas[0] == 1 and sum(llamadas[1:]) == n and len(llamadas) == 1 + math.ceil(n / 10)
    antes = len(llamadas)
    ret.search("texto numero")
    assert len(llamadas) == antes + 1                    # solo la consulta; los fragmentos ya están en caché


def test_clave_con_identidad_del_embedder_y_purga_de_huerfanos():
    calls = []
    f1 = emb_for({"gato": [1, 0, 0]}, model="m1")

    def wrap(ts):
        calls.append(len(ts))
        return f1(ts)
    wrap.model_id = "m1"
    ret = rr.Retriever(DOCS, embed_fn=wrap)
    ret.search("gato")
    n1 = len(ret._vecs)
    assert n1 == len(ret.chunks)
    f2 = emb_for({"gato": [1, 0, 0]}, model="m2")
    ret.embed_fn = f2                                    # otro modelo: no reutiliza vectores del anterior
    c0 = ret.embed_calls
    ret.search("gato")
    assert ret.embed_calls > c0 and {k[0] for k in ret._vecs} == {"m2"}
    f4 = emb_for({"gato": [1, 0, 0, 0]}, model="m2", dim=4)             # misma etiqueta, otra dimensión
    f4.dim = 4
    ret.embed_fn = f4
    ret.search("gato")
    assert {k[1] for k in ret._vecs} == {4} and {k[0] for k in ret._vecs} == {"m2/4"}
    ret.remove_document("a.md")
    assert len(ret._vecs) == len(ret.chunks) and all(k[2] in {c.sha for c in ret.chunks} for k in ret._vecs)
    ret.add_document("a.md", "otro texto nuevo")
    ret.remove_document("b.md")
    assert {k[2] for k in ret._vecs} <= {c.sha for c in ret.chunks}


def test_cache_de_resultados_incluye_version_y_modelo():
    ret = rr.Retriever(DOCS, embed_fn=emb_for({"gato": [1, 0, 0]}, model="m1"))
    ret.search("gato")
    assert ret.search("gato").cached
    ret.embed_fn = emb_for({"gato": [1, 0, 0]}, model="m2")
    assert not ret.search("gato").cached
    v = ret._version
    ret.add_document("z.md", "nuevo")
    assert ret._version == v + 1 and not ret.search("gato").cached


def test_embed_fn_con_longitud_incorrecta_degrada_a_bm25():
    ret = rr.Retriever(DOCS, embed_fn=lambda ts: [[1.0, 0.0]] if len(ts) > 1 else [[1.0, 0.0]])
    assert ret.search("gato").results                    # no lanza


# ═══ AME-023 ═════════════════════════════════════════════════════════════
def test_next_ms_acotado_con_histograma():
    c = cr.CrossReranker(lambda p: [0.0] * len(p), window=8)
    for _ in range(100):
        c.score("q", ["a"])
    lat = c.latency()
    assert len(c.next_ms) == 8 and lat["infer"]["count"] == 99 and sum(lat["infer"]["hist"]) == 99


def test_acepta_float32_numpy_y_rechaza_invalidos():
    np = pytest.importorskip("numpy")
    c = cr.CrossReranker(lambda p: np.array([0.5] * len(p), dtype=np.float32))
    out = c.score("q", ["a", "b"])
    assert out == [0.5, 0.5] and all(type(x) is float for x in out)
    for malo in (np.array([np.nan], dtype=np.float32), ["1.0"], [None], [np.float32("inf")]):
        with pytest.raises(ValueError):
            cr.CrossReranker(lambda p, m=malo: m).score("q", ["a"])


def test_mide_load_warmup_e_inferencia_por_separado():
    t = [0.0]

    def predict(p):
        t[0] += 3.0
        return [0.0] * len(p)
    c = cr.CrossReranker(predict, clock=lambda: t[0], budget_next_ms=2_500)
    assert c.warmup() == 3000.0 and c.calls == 0 and c.strikes == 0
    c.score("q", ["a"])
    lat = c.latency()
    assert lat["warmup_ms"] == 3000.0 and lat["first_ms"] == 3000.0 and c.strikes == 1 and lat["infer"]["count"] == 1
    r, _ = cr.load_local_reranker("es", loader=lambda n: (lambda p: [0.0] * len(p)))
    assert r.load_ms is not None and r.load_ms >= 0


def _rep(real=(1, 0.5, 0.5), syn=(1, 0.5, 0.5), ar=None, asyn=None):
    def part(x, ab):
        return {"n": x[0], "mrr_at_k": x[1], "recall_at_k": x[2], "sin_respuesta": {"n": 1 if ab is not None else 0, "abstention_rate": ab}}
    return {"real": part(real, ar), "synthetic": part(syn, asyn)}


def test_decide_enable_por_particiones():
    base = _rep()
    assert cr.decide_enable(base, _rep(real=(1, 0.9, 0.9)))["enable"] is True
    # mejora sintética pero empeora lo real: antes (mezclado) podía activarse; ahora no
    d = cr.decide_enable(_rep(real=(1, 0.8, 0.8), syn=(9, 0.5, 0.5)), _rep(real=(1, 0.6, 0.6), syn=(9, 0.9, 0.9)))
    assert d["enable"] is False and "real.mrr_at_k" in d["worse"]
    # empeora la abstención en sin-respuesta
    d = cr.decide_enable(_rep(ar=1.0), _rep(real=(1, 0.9, 0.9), ar=0.0))
    assert d["enable"] is False and "real.sin_respuesta" in d["worse"]
    assert cr.decide_enable(base, base)["enable"] is False
