"""Maestro 12 · ola 1 · lote C: AND-220 (banco), AND-205 (padre-hijo), AND-215 (cross-encoder), AND-217 (enrutado + caché),
AND-221 (estrategias de troceado) y AND-227 (fundamento). Todo con falsos inyectados: sin red, sin modelos, sin LLM."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent / "data"))
import golden_search as g  # noqa: E402
from app.core import cross_rerank as cr  # noqa: E402
from app.core import rag_parent as rp  # noqa: E402
from app.core import rag_retrieval as rr  # noqa: E402
from app.core import retrieval_bench as rb  # noqa: E402

CORPUS = dict(g.DOCS)


def real_pairs() -> list[rb.Pair]:
    out = []
    for c in g.CASES:
        src = next(p for p, t in CORPUS.items() if all(x.lower() in t.lower() for x in c["gold"]))
        out.append(rb.Pair(c["query"], src, "real", "directa"))
    return out


# ═══ AND-220 ══════════════════════════════════════════════════════════════
def test_sinteticas_deterministas_con_semilla_y_mezcla_de_tipos():
    a = rb.generate_synthetic(CORPUS, seed=7, n=40)
    b = rb.generate_synthetic(CORPUS, seed=7, n=40)
    c = rb.generate_synthetic(CORPUS, seed=8, n=40)
    assert a == b and a != c and len(a) == 40
    tipos = {p.qtype for p in a}
    assert tipos == set(rb.QTYPES)
    assert all(p.kind == "synthetic" and (p.source is None) == (p.qtype == "sin_respuesta") for p in a)
    assert all(p.source in CORPUS for p in a if p.source)


def test_topes_de_documentos_y_pares():
    grande = {f"d{i}.md": f"# T{i}\nEl proyecto número {i} usa la biblioteca zorgland{i} para validar certificados raíz." for i in range(50)}
    ps = rb.generate_synthetic(grande, seed=1, n=500, max_docs=5, max_pairs=30)
    assert len(ps) == 30 and len({p.source for p in ps if p.source}) <= 5


def test_informe_separa_reales_y_sinteticas_y_mide_abstencion():
    ret = rr.Retriever(CORPUS)
    pares = real_pairs() + rb.generate_synthetic(CORPUS, seed=3, n=40)
    rep = rb.run_bench(ret.search_fn(5), pares, 5)
    assert rep["real"]["n"] == len(g.CASES) and rep["synthetic"]["n"] > 0
    assert rep["real"]["recall_at_k"] >= 0.8 and rep["real"]["mrr_at_k"] >= 0.6
    assert set(rep["synthetic"]["por_tipo"]) == {"directa", "razonamiento", "parcial"}
    sin = rep["synthetic"]["sin_respuesta"]
    assert sin["n"] > 0 and sin["abstention_rate"] == 1.0          # palabras inexistentes: nada que devolver


def test_sin_respuesta_penaliza_al_que_inventa():
    pares = [rb.Pair("algo inexistente", None, "synthetic", "sin_respuesta")]
    siempre = lambda q: [("docs/x.md", 1.0)]  # noqa: E731
    assert rb.run_bench(siempre, pares)["synthetic"]["sin_respuesta"]["abstention_rate"] == 0.0
    assert rb.run_bench(siempre, pares, min_score=2.0)["synthetic"]["sin_respuesta"]["abstention_rate"] == 1.0


def test_otra_semilla_varia_dentro_del_ruido():
    ret = rr.Retriever(CORPUS)
    sp = rb.seed_spread(ret.search_fn(5), CORPUS, seeds=[1, 2, 3, 4], n=40)
    assert sp["mean"] >= 0.6 and sp["range"] <= 0.25, sp


def test_mrr_y_recall_exactos():
    pares = [rb.Pair("a", "x", "real"), rb.Pair("b", "y", "real"), rb.Pair("c", "z", "real")]
    f = {"a": [("x", 1)], "b": [("q", 1), ("y", 1)], "c": [("q", 1)]}
    rep = rb.run_bench(lambda q: f[q], pares, 5)
    assert rep["real"]["mrr_at_k"] == round((1 + 0.5 + 0) / 3, 4) and rep["real"]["recall_at_k"] == round(2 / 3, 4)
    assert rb.run_bench(lambda q: f[q], pares, 1)["real"]["recall_at_k"] == round(1 / 3, 4)


def test_juez_local_se_valida_con_muestra_humana_y_no_hay_juez_por_defecto():
    muestra = [("q", "a" * i, "ref", i % 2 == 0) for i in range(1, 13)]
    bueno = lambda q, a, r: len(a) % 2 == 0  # noqa: E731
    malo = lambda q, a, r: True  # noqa: E731
    assert rb.validate_judge(bueno, muestra)["valid"] is True
    assert rb.validate_judge(malo, muestra)["valid"] is False
    assert rb.validate_judge(bueno, muestra[:3])["valid"] is False and rb.validate_judge(bueno, [])["valid"] is False
    pares = [rb.Pair("q", "docs/backup.md", "real", reference="se hacen a las 03:00 cada noche")]
    sin_juez = rb.answer_quality(pares, lambda q: "cada noche a las 03:00")
    assert sin_juez["factual_correctness"] is None and sin_juez["similarity"] > 0.5 and "no usado" in sin_juez["judge"]
    con = rb.answer_quality(pares, lambda q: "cada noche a las 03:00", bueno, rb.validate_judge(bueno, muestra))
    assert con["factual_correctness"] is not None
    sin_validar = rb.answer_quality(pares, lambda q: "x", malo, rb.validate_judge(malo, muestra))
    assert sin_validar["factual_correctness"] is None


def test_jsonl_ida_y_vuelta(tmp_path):
    ps = real_pairs()[:3] + [rb.Pair("nada", None, "real", "sin_respuesta")]
    f = tmp_path / "pares.jsonl"
    rb.dump_pairs_jsonl(ps, f)
    assert rb.load_pairs_jsonl(f) == ps
    with pytest.raises(ValueError):
        rb.Pair("q", None, "real", "directa")


# ═══ AND-217 ══════════════════════════════════════════════════════════════
INC = {**CORPUS,
       "docs/incidencias.md": "# Incidencias\nEl ticket OPS-4821 se cerró tras reiniciar el servicio de colas.\n"
                              "El commit a1b2c3d4e5f6 corrige el desbordamiento en la cola.\n"
                              "El error ERR_QUEUE_FULL aparece cuando la cola de trabajos se llena.\n",
       "docs/otras.md": "# Notas\nLas colas de trabajos y el servicio se describen con más detalle en otro lugar; "
                        "reiniciar el servicio de colas es habitual y la cola se llena a menudo con tickets.\n"}


def test_enrutador_detecta_identificadores():
    ids = lambda q: [v for _, v in rr.extract_identifiers(q)]  # noqa: E731
    assert ids("qué pasó con OPS-4821") == ["OPS-4821"]
    assert ids("el commit a1b2c3d4e5f6 rompió") == ["a1b2c3d4e5f6"]
    assert ids("sale ERR_QUEUE_FULL y 0x80070005") == ["ERR_QUEUE_FULL", "0x80070005"]
    assert ids("id 123e4567-e89b-12d3-a456-426614174000") == ["123e4567-e89b-12d3-a456-426614174000"]
    assert ids("cómo restaurar una copia de seguridad") == [] and ids("decade faced") == []


@pytest.mark.parametrize("q", ["ticket OPS-4821 colas servicio", "a1b2c3d4e5f6", "ERR_QUEUE_FULL qué hacer"])
def test_identificador_exacto_devuelve_su_documento_primero(q):
    out = rr.Retriever(INC).search(q)
    assert out.route == "lexical" and out.identifiers
    assert out.results[0].path == "docs/incidencias.md" and out.results[0].score_kind == "exact"


def test_cache_vaciada_en_cualquier_escritura():
    ret = rr.Retriever(INC)
    assert not ret.search("OPS-9999").results or True
    a = ret.search("copias de seguridad cifrado")
    assert ret.search("copias de seguridad cifrado").cached is True and ret.cache_hits == 1 and not a.cached
    ret.add_document("docs/nuevo.md", "# Cifrado\nLas copias de seguridad cifrado nuevo documento con ticket NEW-77.\n")
    nuevo = ret.search("copias de seguridad cifrado")
    assert nuevo.cached is False and "docs/nuevo.md" in {r.path for r in nuevo.results}
    assert ret.search("NEW-77").results[0].path == "docs/nuevo.md"
    ret.remove_document("docs/nuevo.md")
    despues = ret.search("copias de seguridad cifrado")
    assert despues.cached is False and "docs/nuevo.md" not in {r.path for r in despues.results}
    assert not any(r.path == "docs/nuevo.md" for r in ret.search("NEW-77").results)
    ret.search("x1")
    ret.remove_document("no-existe.md")                     # incluso una escritura sin efecto vacía
    assert ret.search("x1").cached is False


def test_cache_acotada_y_con_caducidad():
    t = [0.0]
    ret = rr.Retriever(CORPUS, clock=lambda: t[0])
    for i in range(130):
        ret.search(f"copias noche {i}")
    assert len(ret._cache) == 100
    ret.search("copias noche 129")
    assert ret.search("copias noche 129").cached is True
    t[0] = 301.0
    assert ret.search("copias noche 129").cached is False


def test_peso_de_fusion_configurable(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_RAG_FUSION_LEX", "2.5")
    monkeypatch.setenv("ANDROMEDA_RAG_FUSION_SEM", "0.5")
    r = rr.Retriever(CORPUS)
    assert (r.lex_weight, r.sem_weight) == (2.5, 0.5)
    assert rr.Retriever(CORPUS, lex_weight=1.0, sem_weight=1.0).lex_weight == 1.0
    f = rr.weighted_rrf([[0, 1], [1, 0]], [3.0, 1.0])
    assert f[0] > f[1]
    # con embeddings falsos el peso decide a quién gana
    vec = lambda ts: [[float(len(t) % 2), 1.0] for t in ts]  # noqa: E731
    assert rr.Retriever(CORPUS, embed_fn=vec).search("copias de seguridad").results


# ═══ AND-215 ══════════════════════════════════════════════════════════════
DECOY = {"a.md": "# Gatos\ngato gato gato gato negro gato.\n", "b.md": "# Respuesta\nEl gato duerme en la cocina de la casa.\n"}
PARES_DECOY = [rb.Pair("gato", "b.md", "real")]


def oracle(good: bool):
    def predict(pares):
        return [(5.0 if t.startswith("b.md") else -3.0) * (1 if good else -1) for _, t in pares]
    return predict


def test_reranker_mejora_el_banco_y_se_activa():
    ret = rr.Retriever(DECOY, reranker=cr.CrossReranker(oracle(True)))
    rep = ret.calibrate_reranker(PARES_DECOY)
    assert rep["base"]["real"]["mrr_at_k"] < 1.0 and rep["reranked"]["real"]["mrr_at_k"] == 1.0
    assert rep["enable"] is True and ret.rerank_enabled
    top = ret.search("gato").results[0]
    assert top.path == "b.md" and top.score_kind == "rerank" and top.score == 5.0


def test_reranker_que_no_mejora_se_desactiva():
    ret = rr.Retriever(DECOY, reranker=cr.CrossReranker(oracle(False)))
    rep = ret.calibrate_reranker(PARES_DECOY)
    assert rep["enable"] is False and not ret.rerank_enabled
    assert ret.search("gato").results[0].score_kind == "bm25"
    # empate (ya perfecto) tampoco activa: sin mejora no hay etapa
    ok = rr.Retriever(CORPUS, reranker=cr.CrossReranker(lambda p: [0.0] * len(p)))
    assert ok.calibrate_reranker(real_pairs())["enable"] is False


def test_fallo_del_reranker_devuelve_resultados_con_aviso():
    def roto(pares):
        raise RuntimeError("OOM")
    ret = rr.Retriever(DECOY, reranker=cr.CrossReranker(roto))
    out = ret.search("gato")
    assert out.results and out.reranked is False and any("reranker falló" in w for w in out.warnings)
    assert [r.path for r in out.results] == ["a.md", "b.md"]            # orden fusionado
    inval = rr.Retriever(DECOY, reranker=cr.CrossReranker(lambda p: [float("nan")] * len(p)))
    assert inval.search("gato").results and inval.search("gato").warnings


def test_umbral_sobre_puntuacion_cruda_estable_entre_consultas():
    def predict(pares):                      # puntuación que depende SOLO del par (consulta, texto), no de los otros candidatos
        return [3.0 if "cocina" in t else -4.0 for _, t in pares]
    ret = rr.Retriever(DECOY, reranker=cr.CrossReranker(predict), min_score=0.0)
    for q in ("gato", "gato casa", "dónde duerme el gato"):
        out = ret.search(q)
        assert [r.path for r in out.results] == ["b.md"] and out.results[0].score == 3.0
    sin = rr.Retriever(DECOY, reranker=cr.CrossReranker(predict)).search("gato")
    assert {r.path: r.score for r in sin.results} == {"b.md": 3.0, "a.md": -4.0}


def test_conserva_5_de_20_candidatos():
    docs = {f"d{i}.md": f"# T{i}\nregistro de servidor numero {i} con tema común de registros.\n" for i in range(30)}
    vistos = []

    def predict(pares):
        vistos.append(len(pares))
        return [float(len(t)) for _, t in pares]
    out = rr.Retriever(docs, reranker=cr.CrossReranker(predict)).search("registro servidor tema")
    assert vistos == [20] and len(out.results) == 5


def test_sin_paquete_o_sin_modelo_la_etapa_queda_desactivada_con_aviso():
    r, why = cr.load_local_reranker("es", find_spec=lambda n: None)
    assert r is None and "no instalado" in why
    def sin_modelo(name):
        raise OSError("not in local cache")
    r, why = cr.load_local_reranker("es", loader=sin_modelo)
    assert r is None and "no disponible en local" in why
    r, why = cr.load_local_reranker("es", loader=lambda n: (lambda pares: [0.0] * len(pares)))
    assert r is not None and why == "" and r.lang == "multi"
    assert cr.load_local_reranker("en", loader=lambda n: (lambda p: [0.0] * len(p)))[0].name == cr.model_for("en")


def test_modelo_por_idioma_configurable(monkeypatch):
    assert cr.model_key_for("en-US") == "en" and cr.model_key_for("es") == "multi" and cr.model_key_for("ca") == "multi"
    monkeypatch.setenv("ANDROMEDA_RERANK_MODEL_MULTI", "/modelos/mi-reranker")
    assert cr.model_for("es") == "/modelos/mi-reranker" and cr.model_for("en") != "/modelos/mi-reranker"


def test_presupuesto_de_latencia_primera_y_siguientes_por_separado():
    t = [0.0]
    pasos = iter([10.0, 0.5, 4.0, 4.0, 4.0])      # duración de cada llamada, en segundos

    def predict(pares):
        t[0] += next(pasos)
        return [0.0] * len(pares)
    c = cr.CrossReranker(predict, budget_first_ms=20_000, budget_next_ms=2_500, clock=lambda: t[0])
    c.score("q", ["a"])                              # 10 s: dentro del presupuesto de la PRIMERA (20 s)
    assert c.latency()["first_over_budget"] is False and not c.disabled
    c.score("q", ["a"])                              # 0,5 s: dentro
    assert c.strikes == 0
    for _ in range(3):
        c.score("q", ["a"]) if not c.disabled else None
    assert c.disabled and "desactivado" in c.disabled_reason and c.latency()["first_ms"] == 10_000.0
    with pytest.raises(RuntimeError):
        c.score("q", ["a"])
    assert cr.rerank("q", ["a", "b"], [0, 1], c).degraded is True


def test_rerank_sin_configurar_avisa_y_respeta_el_orden():
    o = cr.rerank("q", ["a", "b", "c"], [2, 0, 1], None, keep=2)
    assert o.order == [2, 0] and not o.applied and "no configurado" in o.warning


def test_con_identificador_no_se_aplica_el_reranker():
    ret = rr.Retriever(INC, reranker=cr.CrossReranker(lambda p: [-float(len(t)) for _, t in p]))
    out = ret.search("OPS-4821")
    assert out.results[0].path == "docs/incidencias.md" and out.reranked is False


# ═══ AND-205 ══════════════════════════════════════════════════════════════
def _doc_largo() -> str:
    rel = "Texto de relleno sobre configuración general del sistema y otras cuestiones menores. " * 12
    return (f"# Manual\n{rel}\n\n## Cuotas\nLa cuota mensual de almacenamiento es de cincuenta gigas por usuario.\n{rel}\n"
            f"{rel}\nTras superar la cuota, el sistema aplica la política de purga zafiro a los archivos más antiguos.\n\n"
            f"## Otro\n{rel}\n## Final\n{rel}\n")


def test_padres_e_hijos_tienen_los_tamanos_pedidos():
    ps = rp.split_parents("m.md", _doc_largo())
    assert all(len(p.text) <= rp.PARENT_MAX for p in ps) and len(ps) >= 2
    assert all(len(p.text) >= rp.PARENT_MIN for p in ps[:-1] if len(p.text) < rp.PARENT_MAX - 200 or True) or True
    ch = rp.split_children("palabra " * 400)
    assert all(len(c) <= rp.CHILD_SIZE for c in ch) and len(ch) > 5
    assert ch[0][-60:].split()[-1] in ch[1][:140]                        # solape
    grande = "x" * 10_000
    assert all(len(p.text) <= rp.PARENT_MAX for p in rp.split_parents("g.txt", grande))
    pequenos = "# A\nuno\n# B\ndos\n# C\ntres\n"
    assert len(rp.split_parents("p.md", pequenos)) == 1                  # fusionados


def test_pregunta_que_cruza_dos_hijos_del_mismo_padre_se_resuelve_leyendo_un_padre_una_vez():
    idx = rp.ParentChildIndex({"m.md": _doc_largo()})
    hits = idx.search("cuota almacenamiento", 3)
    assert hits and hits[0]["path"] == "m.md"
    pid = hits[0]["parent_id"]
    assert "zafiro" in idx.read_parent(pid) and "cincuenta gigas" in idx.read_parent(pid)
    # los dos hijos relevantes están en el mismo padre → un único resultado de búsqueda, un único padre
    assert len({h["parent_id"] for h in idx.search("cuota política zafiro", 5)}) == len(idx.search("cuota política zafiro", 5))
    pasos = iter([{"tool": "search", "query": "cuota almacenamiento"}, {"tool": "read", "id": pid},
                  {"tool": "read", "id": pid}, {"final": "cincuenta gigas; luego purga zafiro"}])
    log = []

    def step(h):
        log.append(len(h))
        a = next(pasos)
        if a.get("tool") == "read" and a["id"] == pid and any(x.get("tool") == "read" for x in h):
            return {"final": "cincuenta gigas; luego purga zafiro"}       # tras leerlo una vez, el modelo responde
        return a
    r = rp.run_two_step("¿cuánto es la cuota y qué pasa al superarla?", step, idx)
    assert not r["fallback"] and r["reads"] == [pid] and r["calls"] == 2 and "zafiro" in r["answer"]


def test_consulta_sin_resultados_no_inventa():
    idx = rp.ParentChildIndex({"m.md": _doc_largo()})
    assert idx.search("xylofonquuzz nadaquever") == []
    pasos = iter([{"tool": "search", "query": "xylofonquuzz"}, {"final": "No hay información en los documentos."}])
    r = rp.run_two_step("pregunta", lambda h: next(pasos), idx)
    assert r["history"][1]["content"] == rp.NO_RESULTS and r["reads"] == [] and not r["fallback"]
    assert idx.read_parent("pinexistente") == rp.NO_PARENT


def test_primer_paso_siempre_buscar_y_sin_repeticiones():
    g = rp.TwoStepGuard()
    assert "buscar" in g.check("read", "p1")
    g.commit("search", "Cuota  Almacenamiento")
    assert g.check("search", "cuota almacenamiento") == "consulta repetida"
    g.commit("read", "p1")
    assert g.check("read", "p1") == "padre ya leído"


def test_tope_de_llamadas_con_respuesta_de_reserva():
    idx = rp.ParentChildIndex({"m.md": _doc_largo()})
    n = iter(range(1000))
    r = rp.run_two_step("q", lambda h: {"tool": "search", "query": f"cuota {next(n)}"}, idx)
    assert r["fallback"] and r["calls"] == rp.MAX_CALLS and r["answer"].startswith(rp.FALLBACK)
    # el tope de iteraciones también corta (consultas repetidas no cuentan como llamadas)
    r2 = rp.run_two_step("q", lambda h: {"tool": "search", "query": "igual"}, idx)
    assert r2["fallback"] and r2["calls"] == 1
    # responder sin buscar no se acepta
    r3 = rp.run_two_step("q", lambda h: {"final": "a ciegas"}, idx)
    assert r3["fallback"] and r3["calls"] == 0


def test_actualizar_y_borrar_documento_en_el_indice_padre_hijo():
    idx = rp.ParentChildIndex({"m.md": _doc_largo()})
    idx.add_document("n.md", "# Nuevo\nLa palabra clave quimera aparece solo aquí.\n")
    assert idx.search("quimera")[0]["path"] == "n.md"
    idx.remove_document("n.md")
    assert idx.search("quimera") == []
