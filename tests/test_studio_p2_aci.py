"""StudioCraft P2: Blueprint, edición de una sola sección en los siete tipos y paso de un entorno a otro."""
import copy
import json

import pytest

from app.artifacts import aci, assemble, contract, env_bridge, provenance
from app.artifacts.store import ArtifactStore, Conflict
from app.environments import blueprint as B
from app.environments import design_system as D
from app.environments import layers, scene

SECS = [
    {"id": "portada", "layout_id": "hero", "title": "Plan 2027", "subtitle": "Lo que haremos y por qué"},
    {"id": "balance", "layout_id": "split_50_50", "title": "Balance", "left": ["Alta más rápida", "Menos bajas"], "right": ["Dos proveedores", "Faltan datos"]},
    {"id": "cifras", "layout_id": "kpi_3col", "title": "Tres cifras", "kpis": [{"value": "131.500 €", "label": "Ingresos", "delta": "+9,6 %"}, {"value": "46", "label": "Clientes"}, {"value": "19 h", "label": "Respuesta"}], "source": "CRM"},
    {"id": "planes", "layout_id": "comparison_table", "title": "Planes", "table": {"header": ["Plan", "Precio"], "rows": [["Mensual", "49"], ["Anual", "39"]]}},
    {"id": "fechas", "layout_id": "timeline", "title": "Fechas", "steps": [{"when": "Enero", "title": "Prueba"}, {"when": "Marzo", "title": "Lanzamiento", "text": "Web y prensa"}]},
    {"id": "ventas", "layout_id": "data_story", "title": "Ventas", "chart": {"kind": "bar", "categories": ["T1", "T2"], "series": [{"name": "Ventas", "values": [10, 20.5]}]}, "points": ["Se dobla"]},
    {"id": "cita", "layout_id": "quote_full", "quote": "Menos, pero mejor.", "author": "Equipo"}]
TIPOS = ["slides", "docs", "sheet", "design", "whiteboard", "page"]


@pytest.fixture
def store(tmp_path):
    return ArtifactStore(tmp_path / "artifacts")


def crea(store, kind, secs=SECS, **kw):
    return aci.assemble(store, B.parse({"env_type": kind, "title": "Plan", "sections": copy.deepcopy(secs), **kw}), D.resolve("tech_slate"))


def test_los_nueve_disenos_y_solo_esos():
    assert set(B.GRID) == set(B.LAYOUT_IDS) and len(B.LAYOUT_IDS) == 9
    with pytest.raises(B.BlueprintError, match="layout_id"):
        B.parse({"env_type": "slides", "title": "x", "sections": [{"layout_id": "tres_tarjetas", "title": "x"}]})


@pytest.mark.parametrize("lay", B.LAYOUT_IDS)
def test_la_reticula_no_se_pisa_y_deja_aire(lay):
    cajas = list(B.GRID[lay].values())
    for i, (x, y, w, h) in enumerate(cajas):
        assert x >= 0 and y >= 0 and x + w <= 12 and y + h <= 12
        for x2, y2, w2, h2 in cajas[i + 1:]:
            assert x + w <= x2 or x2 + w2 <= x or y + h <= y2 or y2 + h2 <= y
    assert B.whitespace(lay) >= B.MIN_WHITESPACE


@pytest.mark.parametrize("mala", [
    {"layout_id": "hero"}, {"layout_id": "split_50_50", "title": "x", "left": ["a"]}, {"layout_id": "kpi_3col", "title": "x", "kpis": [{"value": "1", "label": "a"}]},
    {"layout_id": "timeline", "title": "x", "steps": [{"title": "uno"}]}, {"layout_id": "quote_full", "title": "x"}, {"layout_id": "hero", "title": "x", "color": "red"},
    {"layout_id": "comparison_table", "title": "x", "table": {"header": ["a", "b"], "rows": [["1"]]}},
    {"layout_id": "data_story", "title": "x", "chart": {"categories": ["a", "b"], "series": [{"name": "s", "values": [1]}]}},
    {"layout_id": "data_story", "title": "x", "chart": {"categories": ["a"], "series": [{"name": "s", "values": [float("nan")]}]}}])
def test_blueprint_estricto(mala):
    with pytest.raises(B.BlueprintError):
        B.parse({"env_type": "slides", "title": "x", "sections": [mala]})


def test_un_brief_sin_modelo_no_inventa_nada():
    br = B.parse_brief({"title": "Reunión", "goal": "Decidir proveedor", "points": ["Precio", "Plazo", "Garantía"]})
    bp = B.draft("slides", br)
    texto = " ".join(t for s in bp.sections for t in B.visible_text(s))
    assert [s.layout_id for s in bp.sections] == ["hero", "split_50_50"]
    assert set(texto.split()) <= set("Reunión Decidir proveedor Precio Plazo Garantía".split())


def test_datos_exige_consulta():
    with pytest.raises(B.BlueprintError, match="sql"):
        B.parse({"env_type": "data", "title": "x", "source": "v.csv", "sections": [SECS[5]]})
    bp = B.parse({"env_type": "data", "title": "x", "source": "v.csv", "sections": [{"id": "a", "layout_id": "data_story", "title": "Ventas", "sql": "SELECT mes, sum(v) FROM data GROUP BY 1"}]})
    assert assemble.build(bp, D.resolve())["widgets"][0]["kind"] == "bar"


def test_lint_avisa_de_muros_y_cifras_sin_fuente():
    muro = {"layout_id": "split_50_50", "title": "x", "left": ["palabra " * 15] * 3, "right": ["palabra " * 15] * 3}
    bp = B.parse({"env_type": "slides", "title": "x", "sections": [muro, {**SECS[2], "source": ""}]})
    assert {a["rule"] for a in B.lint(bp)} == {"words", "source"}


@pytest.mark.parametrize("tema", D.THEME_IDS)
@pytest.mark.parametrize("tam", [(1280, 720), (1080, 1350), (1080, 1920), (794, 1123), (1200, 627)])
def test_todos_los_disenos_caben_en_todos_los_formatos(tema, tam):
    st = D.resolve(tema)
    for s in SECS:
        sc = scene.compose(s, st, *tam, footer="Pie", page="1")
        assert sc.overflow == [], (s["layout_id"], sc.overflow)
        assert layers.check_layers(sc.board["layers"]) == []
        assert scene.ink(sc) <= 1 - B.MIN_WHITESPACE or s["layout_id"] in ("data_story", "comparison_table")
        for ly in sc.board["layers"]:
            assert ly["x"] >= -1 and ly["x"] + ly["w"] <= tam[0] + 1 and ly["y"] >= -1 and ly["y"] + ly["h"] <= tam[1] + 2, (s["layout_id"], ly)


def test_cambiar_de_diseno_conserva_el_contenido_y_vuelve():
    s = B.parse({"env_type": "slides", "title": "x", "sections": SECS}).sections
    como_tabla = B.relayout(s[5], "comparison_table")
    assert como_tabla.table.rows == [["T1", "10"], ["T2", "20.5"]]
    assert B.relayout(como_tabla, "data_story").chart == s[5].chart
    assert B.relayout(s[3], "data_story").chart.series[0].values == [49, 39]
    with pytest.raises(B.BlueprintError, match="cifras"):
        B.relayout(s[1], "data_story")
    with pytest.raises(B.BlueprintError):
        B.relayout(s[6], "timeline")


@pytest.mark.parametrize("t,n", [("131.500 €", 131500), ("12,5 %", 12.5), ("1,234.5", 1234.5), ("−21 %", -21), ("0,125", .125), ("Q3 2024", None), ("enero", None), ("", None), ("1 234 567", 1234567)])
def test_leer_cifras(t, n):
    assert B.number(t) == n


# ── DoD: editar la sección 3 deja intactas 1, 2 y 4 ──
@pytest.mark.parametrize("kind", TIPOS)
def test_editar_la_seccion_3_deja_intactas_las_demas(store, kind):
    art = crea(store, kind)
    antes = {p["id"]: json.dumps(p["value"], sort_keys=True) for p in aci._parts(kind, art["content"])}
    ids = list(antes)
    r = aci.patch_section(store, art["id"], ids[2], {"layout_id": "timeline", "title": "Cambiada", "steps": [{"title": "Uno"}, {"title": "Dos"}]})
    despues = aci._parts(kind, store.get(art["id"])["content"])
    assert [p["id"] for p in despues] == ids and r["revision"] == 2
    for p in despues:
        igual = json.dumps(p["value"], sort_keys=True) == antes[p["id"]]
        assert igual is (p["id"] != ids[2]), p["id"]
    assert "Cambiada" in json.dumps(despues[2]["value"], ensure_ascii=False)
    store.step(art["id"], "undo")
    assert store.get(art["id"])["content"] == art["content"]


def test_edicion_fina_en_cada_tipo(store):
    casos = {"slides": ("balance", {"title": "Otro"}), "docs": (None, "# Otro\n\nTexto **nuevo**"), "sheet": ("Planes", {"cells": {"B4": 55}}), "design": ("balance", {"background": "#101010"}),
             "whiteboard": ("balance", {"nodes": {"balance-1": {"text": "Otro"}}}), "page": ("balance", "<section id='balance'><h2>Otro</h2></section>")}
    for kind, (sid, contenido) in casos.items():
        art = crea(store, kind)
        sid = sid or aci.sections(art)[1]["id"]
        hs = {s["id"]: s["hash"] for s in aci.sections(art)}
        nuevo = {s["id"]: s["hash"] for s in aci.patch_section(store, art["id"], sid, contenido)["sections"]}
        assert [k for k in hs if hs[k] != nuevo[k]] == [sid], kind


def test_lo_que_se_sale_de_la_seccion_se_rechaza(store):
    art = crea(store, "page")
    for malo in ("<section>a</section><section>b</section>", "texto suelto", {"html": "<section id='x'>"}, {"css": "x"}, 3):
        with pytest.raises(aci.AciError):
            aci.patch_section(store, art["id"], "balance", malo)
    piz = crea(store, "whiteboard")
    with pytest.raises(aci.AciError, match="ESTE grupo"):
        aci.patch_section(store, piz["id"], "balance", {"nodes": {"cifras-1": {"text": "x"}}})
    with pytest.raises(aci.AciError, match="no existe"):
        aci.patch_section(store, piz["id"], "nada", {"label": "x"})
    assert store.get(piz["id"])["revision"] == 1


def test_si_la_persona_toco_lo_mismo_hay_conflicto_y_si_no_se_rebasa(store):
    art = crea(store, "slides")
    store.patch(art["id"], 1, [{"op": "set", "path": "/slides/3/title", "value": "De la persona"}], actor="user")
    aci.patch_section(store, art["id"], "balance", {"title": "Del agente"}, base_revision=1)
    c = store.get(art["id"])["content"]["slides"]
    assert (c[3]["title"], c[1]["title"]) == ("De la persona", "Del agente")
    with pytest.raises(Conflict):
        aci.patch_section(store, art["id"], "planes", {"title": "Del agente"}, base_revision=1)


def test_documento_sin_ids_y_presentacion_antigua(store):
    d = store.create("docs", "viejo", {"title": "v", "blocks": [{"type": "heading", "level": 1, "text": "A"}, {"type": "paragraph", "text": "a"}, {"type": "heading", "level": 1, "text": "B"}, {"type": "paragraph", "text": "b"}]})
    aci.patch_section(store, d["id"], "part-1", {"markdown": "# A2\n\nuno\n\ndos"})
    assert [b["text"] for b in store.get(d["id"])["content"]["blocks"]] == ["A2", "uno", "dos", "B", "b"]
    s = store.create("slides", "vieja", {"title": "v", "slides": [{"layout": "title", "title": "A"}, {"layout": "bullets", "title": "B", "bullets": ["x"]}]})
    aci.patch_section(store, s["id"], "slide-2", {"bullets": ["y"]})
    assert store.get(s["id"])["content"]["slides"][1] == {"layout": "bullets", "title": "B", "bullets": ["y"]}


def test_el_ensayo_no_modifica_el_original(store):
    art = crea(store, "docs")
    copia = copy.deepcopy(art["content"])
    aci.prepare_section(art, aci.sections(art)[2]["id"], {"markdown": "# x\n\ny"})
    assert art["content"] == copia and contract.dry_run("docs", art["content"], [{"op": "set", "path": "/title", "value": "z"}])


# ── DoD: flujo encadenado entre dos entornos ──
def test_hoja_a_presentacion_a_documento_con_marca_y_procedencia(store):
    st = D.resolve("swiss_minimal", {"name": "Marca", "theme": "swiss_minimal", "colors": {"primary": "#0b6b3a"}})
    hoja = crea(store, "sheet", [SECS[3], SECS[5]])
    r1 = env_bridge.send(store, hoja["id"], "slides", style=st)
    pres = store.get(r1["id"])
    assert pres["content"]["theme"]["primary"] == "#0b6b3a"
    assert pres["content"]["slides"][0]["table"]["rows"][0] == ["Mensual", "49"] and "Plan (rev. 1)" in pres["content"]["slides"][0]["source"]
    r2 = env_bridge.send(store, pres["id"], "docs", section_id=pres["content"]["slides"][0]["id"])
    doc = store.get(r2["id"])
    assert doc["content"]["theme"]["primary"] == "#0b6b3a"                      # el estilo viaja sin volver a pedirlo
    assert any(b["type"] == "table" and ["Anual", "39"] in b["rows"] for b in doc["content"]["blocks"])
    fuente = provenance.read(store, doc["id"])["sources"][0]
    assert fuente["from"] == pres["id"] and fuente["revision"] == 1 and len(fuente["sha256"]) == 64


def test_datos_conserva_la_consulta_y_no_envia_sin_calcular(store):
    d = store.create("data", "Ventas", {"source": "v.csv", "widgets": [{"id": "w1", "kind": "bar", "title": "Por mes", "sql": "SELECT mes, v FROM data"}]})
    with pytest.raises(aci.AciError, match="actualiza"):
        env_bridge.send(store, d["id"], "slides")
    store.save_data_cache(d["id"], {"updated_at": "x", "dataset": {"dataset_id": "ds-1", "sha256": "ab"}, "widgets": [{"id": "w1", "columns": ["mes", "v"], "rows": [["ene", 3], ["feb", 4.5]], "truncated": False}]})
    r = env_bridge.send(store, d["id"], "slides", section_id="w1")
    s = store.get(r["id"])["content"]["slides"][0]
    assert s["chart"]["series"] == [{"name": "v", "values": [3, 4.5]}] and s["source"] == "v.csv · SQL"
    f = provenance.read(store, r["id"])["sources"][0]
    assert f["queries"] == [{"section": "w1", "sql": "SELECT mes, v FROM data"}] and f["dataset"]["dataset_id"] == "ds-1"
    with pytest.raises(aci.AciError, match="Datos"):
        env_bridge.send(store, r["id"], "data")


@pytest.mark.parametrize("a", TIPOS)
@pytest.mark.parametrize("b", TIPOS)
def test_cualquier_entorno_llega_a_cualquier_otro(store, a, b):
    if a == b:
        return
    art = crea(store, a)
    r = env_bridge.send(store, art["id"], b)
    assert len(r["sections"]) >= 5
    n = len(aci.sections(store.get(r["id"])))
    r2 = env_bridge.send(store, art["id"], b, target_id=r["id"], section_id=aci.sections(art)[1]["id"])
    assert r2["id"] == r["id"] and r2["revision"] == 2 and len(aci.sections(store.get(r["id"]))) == n + 1
