"""Enrutador (auditoría 5-dic): margen entre 1.ª y 2.ª candidata. Casi todas las rutas equivocadas eran «cúmulos ambiguos»."""
from app.capabilities import decision as dec
from app.capabilities.registry import Capability, CapabilityRegistry
from app.capabilities.retrieval import Hit, HybridRetriever, Retrieval, dynamic_k
from eval.andromeda_suites import capacidades as C


def test_dynamic_k_no_depende_del_orden_de_entrada():
    # las confianzas llegan en orden de fusión (RRF), no descendente: antes «una dominante» se decidía con la rival equivocada
    assert dynamic_k([0.2, 0.9, 0.3]) == dynamic_k([0.9, 0.3, 0.2]) == (1, "una dominante")
    assert dynamic_k([0.50, 0.49, 0.48, 0.47])[1] == "cúmulo ambiguo"


def _ctx(hits, **thr):
    reg = CapabilityRegistry()
    for h in hits:
        reg.upsert(Capability(h.id, "skill", h.id, desc_es=h.id))
    ret = HybridRetriever()
    margen = round(hits[0].confidence - max(x.confidence for x in hits[1:]), 4) if len(hits) > 1 else 1.0
    ret.search = lambda q, cands, max_k=5, **_: Retrieval(hits=hits, pool=[h.id for h in hits], k=len(hits), reason="x", margin=margen)   # noqa: ARG005
    return dec.RouterContext(registry=reg, retriever=ret, thresholds={**dec.RISK_THRESHOLDS, **thr})


def test_margen_corto_abstiene_si_la_confianza_no_es_aplastante():
    hits = [Hit("skill:a", 1, confidence=0.50), Hit("skill:b", 1, confidence=0.48)]
    sin = dec.route_capabilities("consulta cualquiera", _ctx(hits))
    assert sin.outcome == "ROUTE" and sin.margin == 0.02                       # por defecto no cambia nada (margen desactivado)
    con = dec.route_capabilities("consulta cualquiera", _ctx(hits, margin=0.05))
    assert con.outcome == "NINGUNA" and "ambigua" in con.reason and "casi empatadas" in con.discarded[-1]["reason"]


def test_margen_suficiente_o_confianza_muy_alta_siguen_rutando():
    claro = [Hit("skill:a", 1, confidence=0.60), Hit("skill:b", 1, confidence=0.40)]
    assert dec.route_capabilities("q", _ctx(claro, margin=0.05)).outcome == "ROUTE"
    fuerte = [Hit("skill:a", 1, confidence=0.95), Hit("skill:b", 1, confidence=0.94)]      # ≥ umbral + MARGIN_SURE: la evidencia manda
    assert dec.route_capabilities("q", _ctx(fuerte, margin=0.05)).outcome == "ROUTE"
    sola = [Hit("skill:a", 1, confidence=0.50)]
    assert dec.route_capabilities("q", _ctx(sola, margin=0.5)).outcome == "ROUTE"            # sin rival no hay ambigüedad


def test_umbral_margin_se_lee_de_thresholds_json(tmp_path):
    import json

    from app.capabilities.agent_hook import CapabilityHub
    h = CapabilityHub(tmp_path)
    h.dir.mkdir(parents=True, exist_ok=True)
    (h.dir / "thresholds.json").write_text(json.dumps({"by_embedder": {"ollama|m|1": {"low": 0.4, "margin": 0.07}}, "margin": 0.02, "basura": 9}), "utf-8")
    assert h.thresholds("ollama|m|1")["margin"] == 0.07 and h.thresholds("otro")["margin"] == 0.02 and "basura" not in h.thresholds()


def _fila(i, esperada, elegida, conf, margen, part="calibration", riesgo="low"):
    return {"id": f"c{i}", "ok": elegida == esperada, "esperada": esperada, "elegida": elegida, "outcome": "ROUTE" if elegida else "NINGUNA", "confianza": conf,
            "margen": margen, "riesgo": riesgo, "particion": part}


def _filas_ambiguas():
    f = [_fila(i, "x", "x", 0.60, 0.20) for i in range(10)]                                   # buenas: margen amplio
    f += [_fila(100 + i, None, "y", 0.60, 0.01) for i in range(6)]                           # malas con la MISMA confianza pero margen mínimo
    return f


def test_calibrar_adopta_el_margen_cuando_separa_lo_que_la_confianza_no_separa():
    r = C.calibrar_umbrales(_filas_ambiguas())
    assert r["margen"] > 0.01 and r["umbrales"]["margin"] == r["margen"] and r["equivocada_calibracion"] == 0
    reaplicado = C._con_umbrales(_filas_ambiguas(), r["umbrales"])
    assert [x["elegida"] for x in reaplicado if x["esperada"] is None] == [None] * 6 and all(x["ok"] for x in reaplicado)


def test_calibrar_no_adopta_margen_si_el_umbral_ya_separa_bien():
    # las malas tienen confianza baja: el umbral ya las separa, el margen no gana ningún caso y no se adopta (cuesta recall)
    filas = [_fila(i, "x", "x", 0.60, 0.20) for i in range(10)] + [_fila(100 + i, None, "y", 0.30, 0.01) for i in range(4)]
    r = C.calibrar_umbrales(filas)
    assert r["margen"] == 0.0 and "margin" not in r["umbrales"] and r["ok_calibracion"] == 1.0
    assert C.calibrar_umbrales([_fila(i, "x", "x", 0.6, 0.2) for i in range(10)])["margen"] == 0.0
