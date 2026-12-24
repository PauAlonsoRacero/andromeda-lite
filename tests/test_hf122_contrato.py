"""1.2 · operaciones tipadas por entorno, reparador de parches y Deshacer/Rehacer comunes a persona y asistente."""
from __future__ import annotations

import json
import threading

import pytest

from app.artifacts import contract as C
from app.artifacts import kinds as K
from app.artifacts.store import ArtifactError, ArtifactStore, Conflict


@pytest.fixture
def s(tmp_path):
    return ArtifactStore(tmp_path / "art")


def doc(n=3):
    return {"title": "d", "blocks": [{"type": "paragraph", "text": f"p{i}", "id": f"baaaaa{i}"} for i in range(n)]}


HOJA = {"columns": 3, "rows": [["a", 1, ""], ["b", 2, ""], ["total", "=SUM(B1:B2)", "=B3*2"]]}
LIENZO = {"tokens": {}, "artboards": [{"id": "a1", "name": "x", "kind": "svg", "width": 400, "height": 300, "layers": [
    {"id": "c1", "type": "rect", "x": 10, "y": 10, "w": 100, "h": 50, "fill": "#112233"}, {"id": "c2", "type": "text", "x": 200, "y": 90, "w": 60, "h": 20, "text": "hola"}]}]}
PIZARRA = {"nodes": [{"id": f"n{i}", "kind": "note", "text": f"t{i}", "x": i * 200, "y": 0, "w": 100, "h": 50} for i in range(1, 4)],
           "edges": [{"id": "e1", "from": "n1", "to": "n2"}, {"id": "e2", "from": "n2", "to": "n3"}], "groups": []}
PANEL = {"source": "d.csv", "widgets": [{"id": "w1", "kind": "table", "title": "t", "sql": "SELECT 1"}]}


# ── contrato ──
def test_docs_tipadas_en_un_lote(s):
    a = s.create("docs", "d", doc())
    r = s.patch(a["id"], 1, [{"op": "insert_block", "after": "baaaaa0", "block": {"type": "heading", "level": 1, "text": "H"}},
                             {"op": "update_block", "id": "baaaaa1", "fields": {"text": "nuevo"}}, {"op": "delete_block", "index": 3}, {"op": "reorder", "id": "baaaaa1", "to": 0}])
    assert [b["text"] for b in r["content"]["blocks"]] == ["nuevo", "p0", "H"]
    assert len({b["id"] for b in r["content"]["blocks"]}) == 3


def test_slides_tipadas(s):
    a = s.create("slides", "d", {"title": "t", "slides": [{"layout": "title", "title": "A"}, {"layout": "title", "title": "B"}]})
    r = s.patch(a["id"], 1, [{"op": "add_slide", "slide": {"layout": "bullets", "title": "C", "bullets": ["x"]}}, {"op": "set_notes", "index": 2, "notes": "di esto"},
                             {"op": "update_slide", "index": 0, "fields": {"subtitle": "s"}}, {"op": "reorder", "index": 2, "to": 0}, {"op": "delete_slide", "index": 2}])
    assert [(x["title"], x.get("notes"), x.get("subtitle")) for x in r["content"]["slides"]] == [("C", "di esto", None), ("A", None, "s")]


def test_hoja_insertar_fila_desplaza_las_formulas(s):
    a = s.create("sheet", "h", HOJA)
    r = s.patch(a["id"], 1, [{"op": "add_row", "before": 2, "values": ["nuevo", 10]}])
    assert r["content"]["rows"] == [["a", 1, ""], ["nuevo", 10, ""], ["b", 2, ""], ["total", "=SUM(B1:B3)", "=B4*2"]]
    r = s.patch(a["id"], 2, [{"op": "add_row", "values": ["fin"]}, {"op": "set_formula", "ref": "C1", "formula": "B1+1"}, {"op": "set_cell", "ref": "A1", "value": "z"}])
    assert r["content"]["rows"][4] == ["fin", "", ""] and r["content"]["rows"][0] == ["z", 1, "=B1+1"]


def test_hoja_formulas_de_otra_pestana_y_formato(s):
    libro = {"version": 2, "active": 0, "sheets": [{"name": "Datos", "columns": 2, "rows": [["x", 1], ["y", 2]]},
                                                 {"name": "Res", "columns": 1, "rows": [["=Datos!B2"], ["=SUM(Datos!B1:B2)"], ["=A1"]]}]}
    a = s.create("sheet", "h", libro)
    r = s.patch(a["id"], 1, [{"op": "add_row", "sheet": "Datos", "before": 1, "values": ["w", 5]}, {"op": "format_range", "range": "Datos!A1:B1", "style": {"bold": True, "bg": "yellow"}},
                             {"op": "format_range", "range": "Datos!A1:B1", "style": {"bg": "blue"}}])
    assert [x[0] for x in r["content"]["sheets"][1]["rows"]] == ["=Datos!B3", "=SUM(Datos!B2:B3)", "=A1"]
    cf = r["content"]["sheets"][0]["cf"]
    assert [(x["op"], x["style"]) for x in cf] == [("not_empty", {"bg": "#d6e9ff"}), ("empty", {"bg": "#d6e9ff"})]            # se sustituye, no se acumula
    assert s.export(a["id"], "xlsx")[0]


def test_diseno_tipadas_regenera_el_svg(s):
    a = s.create("design", "d", LIENZO)
    r = s.patch(a["id"], 1, [{"op": "add_node", "node": {"type": "text", "text": "Título"}}, {"op": "update_style", "ids": ["c1", "c2"], "style": {"opacity": 0.5}},
                             {"op": "align", "ids": ["c1", "c2"], "edge": "right"}, {"op": "align", "ids": ["c3"], "edge": "center"}])
    ly = r["content"]["artboards"][0]["layers"]
    assert ly[0]["x"] == 160 and ly[1]["x"] == 200 and ly[2]["x"] == 0 and ly[0]["opacity"] == 0.5
    assert "Título" in r["content"]["artboards"][0]["source"]


def test_pizarra_datos_y_pagina(s):
    a = s.create("whiteboard", "p", PIZARRA)
    r = s.patch(a["id"], 1, [{"op": "group", "ids": ["n1", "n3"], "label": "G"}, {"op": "delete_node", "id": "n2"}, {"op": "add_node", "node": {"text": "nueva"}}])
    c = r["content"]
    assert c["edges"] == [] and [n.get("group") for n in c["nodes"]] == ["g1", "g1", None] and len({n["id"] for n in c["nodes"]}) == 3
    d = s.create("data", "p", PANEL)
    r = s.patch(d["id"], 1, [{"op": "add_widget", "widget": {"kind": "bar", "sql": "SELECT 2"}}, {"op": "update_widget", "id": "w1", "fields": {"title": "T"}}])
    assert [(w["id"], w["title"]) for w in r["content"]["widgets"]] == [("w1", "T"), ("w2", "")]
    g = s.create("page", "p", {"html": "<p>uno dos dos</p>"})
    assert "<p>1 dos" in s.patch(g["id"], 1, [{"op": "replace_text", "find": "uno", "replace": "1"}])["content"]["html"]
    with pytest.raises(ValueError, match="2 veces"):
        s.patch(g["id"], 2, [{"op": "replace_text", "find": "dos", "replace": "x"}])


@pytest.mark.parametrize("kind,op,frag", [
    ("docs", {"op": "insert_block"}, "«block» falta"), ("docs", {"op": "update_block", "fields": {"text": "x"}}, "id"),
    ("docs", {"op": "delete_block", "index": 0, "extra": 1}, "no existe en el contrato"), ("slides", {"op": "set_notes", "index": "0", "notes": "x"}, "index"),
    ("sheet", {"op": "set_formula", "ref": "A1", "formula": "=WEBSERVICE(1)"}, "no es una fórmula"), ("design", {"op": "align", "ids": ["c1"], "edge": "diagonal"}, "edge"),
])
def test_contrato_estricto(s, kind, op, frag):
    cont = {"docs": doc(), "slides": {"title": "t", "slides": [{"layout": "title", "title": "A"}]}, "sheet": HOJA, "design": LIENZO}[kind]
    a = s.create(kind, "x", cont)
    with pytest.raises(ValueError, match=frag):
        s.patch(a["id"], 1, [op])
    assert s.get(a["id"])["revision"] == 1


def test_atomico_si_falla_una_no_se_aplica_ninguna(s):
    a = s.create("docs", "d", doc())
    with pytest.raises(ValueError):
        s.patch(a["id"], 1, [{"op": "update_block", "index": 0, "fields": {"text": "X"}}, {"op": "delete_block", "index": 99}])
    assert s.get(a["id"])["content"] == a["content"]


def test_todos_los_entornos_tienen_contrato_y_se_anuncia_al_agente():
    from app.artifacts.tools import patch_description
    for k in K.all_kinds():
        assert C.MODELS[k.name] and all(op in C.DOC[k.name] for op in C.MODELS[k.name]), k.name
        assert C.DOC[k.name] in K.ops_doc_of(k)
    assert "insert_block" in patch_description()


# ── reparador ──
@pytest.mark.parametrize("ops,texto", [
    ('```json\n[{"op":"set","path":"/blocks/0/text","value":"ok"},]\n```', "ok"),
    ({"ops": [{"op": "replace", "path": "blocks[0].text", "value": "ok"}]}, "ok"),
    ([{"action": "update_block", "index": "0", "fields": '{"text": "ok"}'}], "ok"),
    ([{"update_block": {"index": 0, "fields": {"text": "ok"}}}], "ok"),
    ([{"op": "set", "path": "/blocks/0", "value": {"text": "ok, } ,]"}}], "ok, } ,]"),
])
def test_repara_lo_evidente(ops, texto):
    listo, n = C.prepare("docs", doc(), ops)
    assert 1 <= n <= C.MAX_REPAIRS and C.dry_run("docs", doc(), listo)["blocks"][0]["text"] == texto


def test_repara_significado_en_otros_entornos():
    listo, _ = C.prepare("slides", {"title": "t", "slides": [{"layout": "title", "title": "A"}]}, [{"op": "set", "path": "/slides/0/notes", "value": "n"}, {"op": "add_slide", "slide": {"title": "B", "bullets": ["x"]}}])
    r = C.dry_run("slides", {"title": "t", "slides": [{"layout": "title", "title": "A"}]}, listo)
    assert r["slides"][0]["notes"] == "n" and r["slides"][1]["layout"] == "bullets"
    base = K.get("design").prepare(LIENZO)
    listo, _ = C.prepare("design", base, [{"op": "set", "path": "/artboards/0/layers/0/fill", "value": "#abc"}, {"op": "set", "path": "/artboards/0/layers/0/x", "value": "30"}])
    capa = C.dry_run("design", base, listo)["artboards"][0]["layers"][0]
    assert capa["fill"] == "#aabbcc" and capa["x"] == 30


@pytest.mark.parametrize("ops", ['[{"op":"set","path":"/blocks/0/text","value":"a med', [{"op": "delete_block", "index": 40}], [{"op": "set", "path": "/blocks/0/type", "value": "video"}], []])
def test_lo_que_no_se_entiende_se_rechaza_con_el_error_original(ops):
    with pytest.raises(ValueError):
        C.prepare("docs", doc(), ops)


def test_un_parche_correcto_no_se_toca():
    ops = [{"op": "set", "path": "/blocks/0/text", "value": "  123 "}]
    assert C.prepare("docs", doc(), ops) == (ops, 0)


# ── deshacer / rehacer ──
def texto(a):
    return a["content"]["blocks"][0]["text"]


def test_deshacer_y_rehacer_mezclan_persona_y_asistente(s):
    a = s.create("docs", "d", doc())
    s.patch(a["id"], 1, [{"op": "set", "path": "/blocks/0/text", "value": "persona"}], actor="user")
    s.patch(a["id"], 2, [{"op": "set", "path": "/blocks/0/text", "value": "asistente"}], actor="agent")
    s.set_title(a["id"], "otro")                                                     # el título no es un paso
    u = s.step(a["id"], "undo", 4)
    assert texto(u) == "persona" and u["revision"] == 5 and u["title"] == "otro" and u["hist"]["fwd"] == [4]
    u = s.step(a["id"], "undo")
    assert texto(u) == "p0" and u["hist"]["back"] == []
    with pytest.raises(ArtifactError, match="nada que deshacer"):
        s.step(a["id"], "undo")
    assert texto(s.step(a["id"], "redo")) == "persona"
    r = s.step(a["id"], "redo")
    assert texto(r) == "asistente" and r["hist"]["fwd"] == []
    assert len(s.history(a["id"], all_revisions=True)) == r["revision"]              # el historial no se reescribe


def test_editar_despues_de_deshacer_vacia_rehacer_y_un_grupo_es_un_paso(s):
    a = s.create("docs", "d", doc())
    for i, t in enumerate(("a", "ab", "abc"), 1):
        s.patch(a["id"], i, [{"op": "set", "path": "/blocks/0/text", "value": t}], actor="user", coalesce=True)
    u = s.step(a["id"], "undo")
    assert texto(u) == "p0"
    n = s.patch(a["id"], u["revision"], [{"op": "set", "path": "/blocks/0/text", "value": "z"}], actor="user", coalesce=True)
    assert n["hist"]["fwd"] == [] and texto(s.step(a["id"], "undo")) == "p0"


def test_revision_vieja_no_deshace_nada(s):
    a = s.create("docs", "d", doc())
    s.patch(a["id"], 1, [{"op": "set", "path": "/blocks/0/text", "value": "x"}])
    with pytest.raises(Conflict) as e:
        s.step(a["id"], "undo", 1)
    assert e.value.current["revision"] == 2 and s.get(a["id"])["revision"] == 2


def test_artefacto_anterior_a_la_122_se_puede_deshacer(s):
    a = s.create("docs", "d", doc())
    s.patch(a["id"], 1, [{"op": "set", "path": "/blocks/0/text", "value": "x"}])
    f = s._d(a["id"]) / "artifact.json"
    d = json.loads(f.read_text("utf-8"))
    d.pop("hist")
    f.write_text(json.dumps(d), "utf-8")
    assert texto(s.step(a["id"], "undo")) == "p0"


# ── hallazgos del almacén ──
@pytest.mark.parametrize("kind,cont", [("sheet", {"columns": 1, "rows": [[float("nan")]]}), ("sheet", {"columns": 1, "rows": [[float("inf")]]}),
                                       ("whiteboard", {"nodes": [{"id": "n1", "kind": "note", "text": "", "x": float("nan"), "y": 0, "w": 50, "h": 50}], "edges": [], "groups": []})])
def test_nan_e_infinito_se_rechazan(s, kind, cont):
    with pytest.raises(ValueError, match="NaN"):
        s.create(kind, "x", cont)
    a = s.create("sheet", "x", {"columns": 1, "rows": [[1]]})
    with pytest.raises(ValueError, match="NaN"):
        s.patch(a["id"], 1, [{"op": "cell_set", "ref": "A1", "value": float("inf")}])


def test_conectores_con_id_unico(s):
    a = s.create("whiteboard", "p", PIZARRA)
    r = s.patch(a["id"], 1, [{"op": "remove", "path": "/edges/0"}])
    r = s.patch(a["id"], 2, [{"op": "connect", "from": "n1", "to": "n3"}, {"op": "connect", "from": "n3", "to": "n1"}])
    ids = [e["id"] for e in r["content"]["edges"]]
    assert len(ids) == len(set(ids)) == 3 and ids[0] == "e2"


def test_lienzo_creado_sin_source_no_sale_vacio(s):
    a = s.create("design", "d", LIENZO)
    assert b"hola" in s.export(a["id"], "svg")[0]


def test_registro_de_tipos_con_hilos(monkeypatch):
    monkeypatch.setattr(K, "_LOADED", False)
    fallos = []

    def f():
        try:
            assert len(K.all_kinds()) == 7
        except Exception as exc:                                                     # noqa: BLE001
            fallos.append(exc)
    hs = [threading.Thread(target=f) for _ in range(8)]
    [h.start() for h in hs]
    [h.join() for h in hs]
    assert not fallos
