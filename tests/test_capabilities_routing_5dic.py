"""Maestro de routing r2 — AND-312, 313, 314, 315, 316, 317, 318, 320, 321, 325, 328, 330 (embebedores falsos, sin red)."""
import json

from app.capabilities import decision as dec
from app.capabilities import evalbench, filters
from app.capabilities.embedder import HashEmbedder, PrefixedEmbedder, SharedEmbedder, VersionedIndex, choose_profile
from app.capabilities.registry import Capability, CapabilityRegistry
from app.capabilities.retrieval import HybridRetriever, dynamic_k


def _reg():
    r = CapabilityRegistry()
    caps = [
        Capability("skill:ocr", "skill", "ocr-documentos", desc_es="Lee facturas y PDF escaneados con OCR", desc_en="Read scanned invoices and PDFs with OCR",
                   examples=["revisa este PDF escaneado de una factura", "extrae el texto de una imagen"], requires_vision=True, min_ctx=4000),
        Capability("skill:sql", "skill", "consultas-sql", desc_es="Escribe consultas SQL para bases de datos", desc_en="Write SQL queries for databases",
                   examples=["escribe una consulta sql para ventas por mes"], requires_tools=True),
        Capability("skill:traducir", "skill", "traductor", desc_es="Traduce textos entre idiomas", desc_en="Translate text between languages",
                   examples=["traduce este párrafo al inglés"]),
        Capability("mcp:fs__borrar", "mcp_tool", "borrar_carpeta", desc_es="Borra una carpeta del disco", desc_en="Delete a folder from disk",
                   examples=["borra la carpeta de pruebas", "borra la carpeta ~/tmp/pruebas"], risk="destructive", effects=True, exclusions=["no borres", "don't delete"], confirm_policy=True,
                   required_inputs=["ruta"], input_patterns={"ruta": r"[/~][\w/.-]+"}, requires_tools=True),
        Capability("mcp:mail__enviar", "mcp_tool", "enviar_correo", desc_es="Envía un correo electrónico", desc_en="Send an email",
                   risk="high", effects=True),                                    # efectos sin exclusiones/confirmación → no se enruta sola
        Capability("skill:resumen", "skill", "resumir", desc_es="Resume documentos largos", desc_en="Summarize long documents",
                   examples=["resume este informe de ventas"]),
    ]
    for c in caps:
        r.upsert(c)
    return r


def _ctx(reg=None, **kw):
    reg = reg or _reg()
    emb = HashEmbedder()
    ret = HybridRetriever(emb, VersionedIndex("caps"))
    ret.sync(reg)
    return dec.RouterContext(registry=reg, retriever=ret, **kw)


# ── AND-312 ────────────────────────────────────────────────────────────────
def test_cambiar_de_embebedor_reconstruye_solo_ese_indice_sin_mezclar():
    reg = _reg()
    a, b = VersionedIndex("a"), VersionedIndex("b")
    e1, e2 = HashEmbedder(128), HashEmbedder(64)
    a.sync(reg.index_items(), e1); b.sync(reg.index_items(), e1)
    st = a.sync(reg.index_items(), e2)
    assert st["rebuilt"] and a.embedder_key == e2.key and b.embedder_key == e1.key
    assert all(len(r["vec"]) == 64 for r in a.rows.values()) and all(len(r["vec"]) == 128 for r in b.rows.values())


def test_modelo_se_carga_una_vez_y_hay_cache_de_vectores():
    cargas = []
    def fabrica():
        cargas.append(1)
        return HashEmbedder()
    s = SharedEmbedder(fabrica)
    s.embed_docs(["hola mundo"]); s.embed_docs(["hola mundo", "otro"]); s.embed_query("x")
    assert s.loads == 1 and s.calls == 2                                        # la segunda llamada solo pide «otro»


def test_prefijos_de_la_ficha_y_perfiles():
    vistos = []
    e = PrefixedEmbedder(lambda ts: [vistos.append(t) or [1.0, 0.0] for t in ts], "nomic-embed-text", 2)
    e.embed_query("hola"); e.embed_docs(["doc"])
    assert vistos == ["search_query: hola", "search_document: doc"]
    assert choose_profile("multilingue", ["nomic-embed-text:latest", "bge-m3:latest"]).startswith("bge-m3")


def test_indice_persistido_se_invalida_si_cambia_el_embebedor(tmp_path):
    reg = _reg()
    i = VersionedIndex("p", tmp_path / "i.json"); i.sync(reg.index_items(), HashEmbedder(32))
    j = VersionedIndex("p", tmp_path / "i.json")
    assert j.embedder_key == HashEmbedder(32).key and j.sync(reg.index_items(), HashEmbedder(48))["rebuilt"]


# ── AND-313 ────────────────────────────────────────────────────────────────
def test_registro_sync_por_hash_no_aprobadas_fuera_y_exporta():
    reg = _reg()
    idx = VersionedIndex("x"); emb = HashEmbedder()
    assert idx.sync(reg.index_items(), emb)["added"] == len(reg.searchable())
    c = reg.get("skill:sql"); c.desc_es = "Escribe consultas SQL y optimiza índices"
    assert reg.upsert(c) == "updated"
    st = idx.sync(reg.index_items(), emb)
    assert (st["added"], st["updated"], st["removed"]) == (0, 1, 0)
    reg.upsert(Capability("skill:rara", "skill", "rara", desc_es="rara", trust="unreviewed"))
    reg.upsert(Capability("skill:mala", "skill", "mala", desc_es="mala", scan_findings=2))
    ids = reg.index_items()
    assert "skill:rara" not in ids and "skill:mala" not in ids
    assert json.loads(reg.export_json())["capabilities"] and CapabilityRegistry.from_json(reg.export_json()).get("skill:sql")


def test_overlay_fijado_al_hash_del_original():
    reg = _reg()
    reg.set_overlay("skill:sql", {"exclusions": ["mongodb"]})
    assert reg.get("skill:sql").exclusions == ["mongodb"]
    c = reg.get("skill:sql"); c.exclusions = []; c.name = "sql2"
    reg.upsert(c)
    assert reg.get("skill:sql").exclusions == [] and "skill:sql" in reg.stale_overlays()


# ── AND-321 ────────────────────────────────────────────────────────────────
def test_filtros_previos_no_se_reintroducen():
    reg = _reg()
    ctx = _ctx(reg, policy=filters.FilterPolicy(blocked_ids={"skill:sql"}, allowed_ids={"skill:sql", "skill:ocr", "skill:traducir"}))
    d = dec.route_capabilities("escribe una consulta sql para ventas por mes", ctx)
    assert d.capability_id != "skill:sql" and any(x["id"] == "skill:sql" for x in d.discarded)
    d2 = dec.route_capabilities("resume este informe de ventas", ctx)                # resumir fuera de la lista de permitidas
    assert d2.capability_id != "skill:resumen"


# ── AND-315 ────────────────────────────────────────────────────────────────
def test_k_cero_sin_capacidad_y_k_pequeno_si_inequivoca():
    ctx = _ctx()
    assert dec.route_capabilities("cuéntame un chiste sobre gatos astronautas", ctx).k == 0
    d = dec.route_capabilities("traduce este párrafo al inglés", ctx)
    assert 1 <= d.k <= 2 and d.capability_id == "skill:traducir" and "skill:traducir" in d.pool
    assert dynamic_k([0.9, 0.3]) [0] == 1 and dynamic_k([]) [0] == 0 and dynamic_k([0.5, 0.49, 0.48, 0.2])[0] >= 3


# ── AND-316 ────────────────────────────────────────────────────────────────
def test_tres_estados():
    ctx = _ctx()
    clar = dec.route_capabilities("borra la carpeta de pruebas por favor", ctx)
    assert clar.outcome == "CLARIFY" and clar.missing_inputs == ["ruta"] and clar.pause
    ok = dec.route_capabilities("borra la carpeta ~/tmp/pruebas", ctx)
    assert ok.outcome == "ROUTE" and ok.capability_id == "mcp:fs__borrar" and ok.requirements["min_level"] == "high"
    assert dec.route_capabilities("no borres la carpeta ~/tmp/pruebas", ctx).capability_id != "mcp:fs__borrar"     # exclusión declarada
    ning = dec.route_capabilities("dime qué tiempo hace en Marte", ctx)
    assert ning.outcome == "NINGUNA" and ning.capability_id is None


def test_capacidad_con_efectos_sin_politica_no_se_enruta_sola():
    d = dec.route_capabilities("envía un correo electrónico a Marta", _ctx())
    assert d.capability_id != "mcp:mail__enviar" and any("sin exclusiones" in x["reason"] for x in d.discarded)


# ── AND-314 ────────────────────────────────────────────────────────────────
def test_misma_entrada_misma_decision_y_razon_con_descartadas():
    ctx = _ctx(policy=filters.FilterPolicy(blocked_ids={"skill:resumen"}))
    a = dec.route_capabilities("resume este informe de ventas", ctx, request_id="r1").as_dict()
    b = dec.route_capabilities("resume este informe de ventas", ctx, request_id="r1").as_dict()
    assert a == b and any(x["id"] == "skill:resumen" and x["reason"] for x in a["discarded"]) and a["version"] == dec.VERSION


def test_escapatoria_sin_router():
    d = dec.route_capabilities("[sin-router] traduce este párrafo al inglés", _ctx())
    assert d.outcome == "NINGUNA" and "escapatoria" in d.reason


# ── AND-320 ────────────────────────────────────────────────────────────────
def test_requisitos_de_la_capacidad_filtran_modelos():
    niveles = {"low": "m-low", "mid": "m-mid", "high": "m-high"}
    caps = {"m-low": {"tools": False, "vision": False, "ctx_max": 2000}, "m-mid": {"tools": True, "vision": False, "ctx_max": 8000},
            "m-high": {"tools": True, "vision": True, "ctx_max": 32000}}
    ctx = _ctx(model_by_level=niveles, model_caps=lambda m: caps[m])
    d = dec.route_capabilities("revisa este PDF escaneado de una factura", ctx)
    assert d.outcome == "ROUTE" and d.eligible_levels == ["high"]
    sin_vision = _ctx(model_by_level={"low": "m-low", "mid": "m-mid"}, model_caps=lambda m: caps[m])
    d2 = dec.route_capabilities("revisa este PDF escaneado de una factura", sin_vision)
    assert d2.outcome == "NINGUNA" and any("ningún modelo" in x["reason"] for x in d2.discarded)
    d3 = dec.route_capabilities("borra la carpeta ~/tmp/pruebas", _ctx(model_by_level=niveles, model_caps=lambda m: caps[m]))
    assert d3.eligible_levels == ["high"]                                          # riesgo destructivo sube el suelo


# ── AND-317 ────────────────────────────────────────────────────────────────
def test_entrega_segun_modelo_y_una_sola_busqueda():
    niveles = {"mid": "m-mid"}
    caps = {"m-mid": {"tools": True, "vision": True, "ctx_max": 32000}}
    ctx = _ctx(model_by_level=niveles, model_caps=lambda m: caps[m], model_reliability=lambda m: "irregular")
    d = dec.route_capabilities("escribe una consulta sql para ventas por mes", ctx)
    assert d.delivery_mode == "auto"                                               # sin llamadas fiables nunca bajo demanda
    d = dec.finalize_delivery(d, "fiable")
    assert d.delivery_mode == "on_demand" and d.adjusted
    assert dec.finalize_delivery(d, "irregular").delivery_mode == "on_demand"      # una sola vuelta
    st = dec.DeliveryState()
    assert st.allow_search() and not st.allow_search()


# ── AND-318 ────────────────────────────────────────────────────────────────
def test_coste_plano_aunque_crezca_el_catalogo():
    reg = _reg()
    ctx = _ctx(reg, budget_tokens=300)
    base = dec.route_capabilities("resume este informe de ventas", ctx).tokens
    for i in range(300):
        reg.upsert(Capability(f"skill:x{i}", "skill", f"x{i}", desc_es=f"herramienta número {i}"))
    ctx.retriever.sync(reg)
    gran = dec.route_capabilities("resume este informe de ventas", ctx)
    assert gran.tokens <= 300 and gran.disclosure[gran.capability_id] >= 1 and len(gran.disclosure) <= 13
    assert base <= 300


# ── AND-330 ────────────────────────────────────────────────────────────────
def test_catalogo_pequeno_entrega_lista_completa_sin_buscar():
    ctx = _ctx(no_retrieve_below=20)
    d = dec.route_capabilities("traduce este párrafo", ctx)
    assert d.delivery_mode == "full_list" and d.k == 0
    big = _ctx(no_retrieve_below=3)
    assert dec.route_capabilities("traduce este párrafo al inglés", big).delivery_mode != "full_list"


# ── AND-325 ────────────────────────────────────────────────────────────────
def test_banco_distingue_curado_y_campo_y_particiones_disjuntas():
    ctx = _ctx()
    casos = [evalbench.Case("traduce este párrafo al inglés", "skill:traducir", "test", group="traducir"),
             evalbench.Case("resume este informe de ventas", "skill:resumen", "test", group="resumen"),
             evalbench.Case("cuéntame un chiste", None, "test", source="field"),
             evalbench.Case("borra la carpeta ~/x", "mcp:fs__borrar", "calibration", risk="destructive", group="borrar")]
    assert evalbench.partitions_disjoint(casos) == []
    assert evalbench.partitions_disjoint(casos + [evalbench.Case("x", "skill:traducir", "calibration", group="traducir")]) == ["traducir"]
    rep = evalbench.run_bench(casos, lambda q: dec.route_capabilities(q, ctx))
    assert set(rep["by_source"]) == {"curated", "field"} and rep["by_source"]["curated"]["top1"] == 1.0
    assert rep["by_source"]["field"]["none_precision"] == 1.0 and rep["latency_ms"]["p95"] >= rep["latency_ms"]["p50"]
    assert evalbench.gate(rep) == [] and evalbench.gate(rep, min_top1=1.01)
    assert evalbench.wilson(0, 0) == (0.0, 1.0)


# ── AND-328 ────────────────────────────────────────────────────────────────
def test_bilingue_la_descripcion_en_espanol_gana_a_solo_ingles():
    bi = CapabilityRegistry()
    solo_en = CapabilityRegistry()
    for reg, es in ((bi, True), (solo_en, False)):
        reg.upsert(Capability("skill:facturas", "skill", "invoice-parser", desc_en="Parse invoices and extract totals",
                              desc_es="Analiza facturas y extrae los totales" if es else "", examples=["extrae el total de esta factura"] if es else []))
        reg.upsert(Capability("skill:otra", "skill", "weather", desc_en="Weather forecast", desc_es="El tiempo" if es else ""))
    q = "extrae el total de esta factura"
    d_bi = dec.route_capabilities(q, _ctx(bi))
    d_en = dec.route_capabilities(q, _ctx(solo_en))
    assert d_bi.capability_id == "skill:facturas" and d_en.capability_id != "skill:facturas"     # la pérdida sin versión en español es medible
    bi.upsert(Capability("skill:t", "skill", "t", desc_en="x", translation_flags={"es": "machine"}))
    assert bi.needs_review() == ["skill:t"]
