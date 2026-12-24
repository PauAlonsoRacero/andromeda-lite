"""1.2 · E2 · Borrar es borrar. Antes «borra el título» no quitaba nada: el título del documento no estaba entre lo que se le enseñaba
al modelo, y en una diapositiva se volvía a poner solo. Las órdenes claras no pasan por el modelo; las demás se comprueban."""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_environments_e2e import entorno  # noqa: E402, F401
from test_gen_entornos_22dic import nuevo, pedir, ver  # noqa: E402

from app.artifacts.gen import erase  # noqa: E402
from app.artifacts.gen.base import GenError  # noqa: E402

DOC = {"title": "Informe anual", "cover": True, "page_numbers": True, "blocks": [
    {"type": "heading", "level": 1, "text": "Informe anual"}, {"type": "paragraph", "text": "Intro."}, {"type": "toc"},
    {"type": "heading", "level": 2, "text": "Ventas"}, {"type": "paragraph", "text": "Suben."}, {"type": "table", "header": ["a", "b"], "rows": [["1", "2"]]},
    {"type": "heading", "level": 3, "text": "Norte"}, {"type": "paragraph", "text": "Bien."},
    {"type": "heading", "level": 2, "text": "Conclusiones"}, {"type": "list", "items": ["x", "y"]}, {"type": "paragraph", "text": "Fin."}]}


def tipos(c):
    return [b["type"][0] + str(b.get("level", "")) for b in c["blocks"]]


@pytest.mark.parametrize("ask", ["borra el título", "Quita el titulo del documento por favor", "elimina el título principal", "puedes borrar el título?", "esborra el títol", "delete the title",
                                 "Remove the document title", "lösche den Titel", "supprime le titre", "删除标题", "把标题删掉"])
def test_el_titulo_del_documento_se_va_de_verdad(ask):
    c = erase.resolve("docs", ask, DOC).content
    assert c["show_title"] is False and not c["cover"] and "Informe anual" not in json.dumps(c["blocks"], ensure_ascii=False)
    assert len(c["blocks"]) == len(DOC["blocks"]) - 1                            # nada más


@pytest.mark.parametrize("ask", ["borra los títulos", "borra todos los títulos", "quita todos los títulos del documento", "delete all the titles", "elimina tots els títols"])
def test_todos_los_titulos(ask):
    c = erase.resolve("docs", ask, DOC).content
    assert not [b for b in c["blocks"] if b["type"] == "heading"] and c["show_title"] is False and len(c["blocks"]) == 7


@pytest.mark.parametrize("ask,queda", [
    ("borra la tabla", lambda c: not any(b["type"] == "table" for b in c["blocks"]) and len(c["blocks"]) == 10), ("quita el índice", lambda c: not any(b["type"] == "toc" for b in c["blocks"])),
    ("elimina la sección Ventas", lambda c: tipos(c) == ["h1", "p", "t", "h2", "l", "p"]), ("borra la sección 2", lambda c: tipos(c)[-1] == "p" and len(c["blocks"]) == 8),
    ("borra el apartado de conclusiones", lambda c: len(c["blocks"]) == 8), ("borra las conclusiones", lambda c: len(c["blocks"]) == 8),
    ("borra el último párrafo", lambda c: c["blocks"][-1]["type"] == "list"), ("borra los párrafos 1 y 3", lambda c: [b["text"] for b in c["blocks"] if b["type"] == "paragraph"] == ["Suben.", "Fin."]),
    ("quita la portada", lambda c: c["cover"] is False and len(c["blocks"]) == 11), ("quita los números de página", lambda c: c["page_numbers"] is False),
    ("borra el título Norte", lambda c: len(c["blocks"]) == 10 and "Bien." in json.dumps(c)), ("borra los subtítulos", lambda c: tipos(c).count("h1") == 1 and not {"h2", "h3"} & set(tipos(c))),
    ("borra todo el documento", lambda c: c["blocks"] == [{"type": "paragraph", "text": ""}] and c["show_title"] is False), ("borra todo", lambda c: len(c["blocks"]) == 1), ("vacía el documento", lambda c: len(c["blocks"]) == 1)])
def test_documento(ask, queda):
    antes = copy.deepcopy(DOC)
    assert queda(erase.resolve("docs", ask, DOC).content) and antes == DOC


@pytest.mark.parametrize("ask", ["borra el título y añade una tabla", "borra el párrafo que habla de Norte", "cambia el título", "borra todo menos la tabla", "¿cómo borro el título?", "quita lo que sobre", "sustituye el título por Hola",
                                 "borra los párrafos repetidos", "hazme un informe"])
def test_lo_que_no_es_un_borrado_claro_va_al_modelo(ask):
    assert erase.resolve("docs", ask, DOC) is None


def test_lo_que_no_esta_se_dice():
    for ask in ("borra las imágenes", "borra la tabla 7"):
        with pytest.raises(GenError) as e:
            erase.resolve("docs", ask, DOC)
        assert e.value.code == "not_there"


def test_seleccion_en_documento():
    c = {"title": "T", "blocks": [{"id": "baaaaa1", "type": "paragraph", "text": "uno dos tres"}, {"id": "baaaaa2", "type": "paragraph", "text": "b"}]}
    assert erase.resolve("docs", "borra esto", c, {"kind": "block", "block": "baaaaa1"}).content["blocks"] == [c["blocks"][1]]
    assert erase.resolve("docs", "bórralo", c, {"kind": "block", "block": "baaaaa1", "start": 4, "end": 7}).content["blocks"][0]["text"] == "uno tres"
    assert erase.resolve("docs", "borra esto", c) is None


DECK = {"title": "D", "slides": [{"layout": "title", "title": "Hola", "subtitle": "sub", "notes": "n1"}, {"layout": "bullets", "title": "Dos", "bullets": ["a", "b"], "notes": "n2"},
                                 {"layout": "chart", "title": "Tres", "chart": {"kind": "bar", "categories": ["a"], "series": [{"name": "s", "values": [1]}]}, "source": "INE"},
                                 {"layout": "two_columns", "title": "Cuatro", "left": ["a"], "right": ["b"]}, {"layout": "section", "title": "Gracias"}]}


@pytest.mark.parametrize("ask,queda", [
    ("borra la diapositiva 3", lambda s: [x["title"] for x in s] == ["Hola", "Dos", "Cuatro", "Gracias"]), ("elimina las diapositivas 2 a 4", lambda s: len(s) == 2), ("borra la última diapositiva", lambda s: s[-1]["title"] == "Cuatro"),
    ("quita las dos últimas diapositivas", lambda s: len(s) == 3), ("delete slides 1 and 5", lambda s: s[0]["title"] == "Dos" and len(s) == 3), ("删除第三张幻灯片", lambda s: len(s) == 4 and s[2]["title"] == "Cuatro"),
    ("borra la portada", lambda s: s[0]["title"] == "Dos"), ("borra la diapositiva de Gracias", lambda s: len(s) == 4), ("borra todos los títulos", lambda s: not any(x["title"] for x in s) and len(s) == 5),
    ("borra el título de la diapositiva 2", lambda s: s[1] == {"layout": "bullets", "title": "", "bullets": ["a", "b"], "notes": "n2"}), ("quita las notas de todas las diapositivas", lambda s: not any("notes" in x for x in s)),
    ("quita las notas", lambda s: not any("notes" in x for x in s)), ("borra el gráfico", lambda s: s[2] == {"layout": "section", "title": "Tres", "source": "INE"}), ("borra el subtítulo", lambda s: "subtitle" not in s[0]),
    ("borra la fuente de la diapositiva 3", lambda s: "source" not in s[2]), ("borra toda la presentación", lambda s: s == [{"layout": "title", "title": ""}])])
def test_presentacion(ask, queda):
    from app.artifacts import kinds
    c = kinds.get("slides").validate(erase.resolve("slides", ask, DECK).content)
    assert queda(c["slides"]), c["slides"]


def test_titulo_de_la_diapositiva_que_se_ve():
    r = erase.resolve("slides", "borra el título", DECK, {"kind": "slide_field", "slide": 1, "field": "title"})
    assert [x["title"] for x in r.content["slides"]] == ["Hola", "", "Tres", "Cuatro", "Gracias"]


HOJA = {"version": 2, "active": 0, "sheets": [{"name": "Ventas", "columns": 5, "header_rows": 1, "freeze": {"rows": 1, "cols": 1}, "cols": [{"type": "text"}, {}, {}, {}, {}],
        "cf": [{"range": "D2:D3", "op": "gt", "value": 1, "style": {"bold": True}}], "charts": [{"kind": "bar", "title": "g", "range": "A1:D3", "at": "G2"}],
        "rows": [["Producto", "Unidades", "Precio", "Total", ""], ["Té", 4, 2, "=B2*C2", ""], ["Café", 10, 3, "=B3*C3", ""], ["Total", "=SUM(B2:B3)", "", "=SUM(D2:D3)", ""]]},
    {"name": "Resumen", "columns": 2, "rows": [["Suma", "=Ventas!D4"], ["", ""]]}]}


def test_columna_de_verdad_con_formulas_y_graficos():
    from app.artifacts import kinds
    from app.artifacts import sheet_engine as E
    c = copy.deepcopy(HOJA)
    c["sheets"][0]["rows"][1][3], c["sheets"][0]["rows"][2][3] = "=B2*2", "=B3*3"
    for ask in ("borra la columna Precio", "elimina la columna C", "quita la tercera columna", "delete column c"):
        n = kinds.get("sheet").validate(erase.resolve("sheet", ask, c).content)
        s = n["sheets"][0]
        assert s["rows"][0] == ["Producto", "Unidades", "Total", ""] and s["charts"][0]["range"] == "A1:C3" and s["cf"][0]["range"] == "C2:C3"
        assert n["sheets"][1]["rows"][0][1] == "=Ventas!C4" and E.evaluate_book(n)["sheets"][1]["values"][0][1] == 38


@pytest.mark.parametrize("ask,queda", [
    ("borra la fila 2", lambda c: c["sheets"][0]["rows"][1][0] == "Café"), ("borra la fila de Café", lambda c: c["sheets"][0]["rows"][2][0] == "Total"), ("borra el gráfico", lambda c: "charts" not in c["sheets"][0]),
    ("quita los colores", lambda c: "cf" not in c["sheets"][0]), ("borra las celdas B2:C3", lambda c: c["sheets"][0]["rows"][1][1:3] == ["", ""] and c["sheets"][0]["rows"][3][1] == "=SUM(B2:B3)"),
    ("elimina la pestaña Resumen", lambda c: len(c["sheets"]) == 1), ("vacía la hoja", lambda c: not any(x for f in c["sheets"][0]["rows"] for x in f)), ("borra las columnas b y c", lambda c: c["sheets"][0]["rows"][0][:2] == ["Producto", "Total"])])
def test_hoja(ask, queda):
    from app.artifacts import kinds
    assert queda(kinds.get("sheet").validate(erase.resolve("sheet", ask, HOJA).content))


def test_pestana_en_uso_no_se_rompe():
    with pytest.raises(GenError) as e:
        erase.resolve("sheet", "borra la pestaña Ventas", HOJA)
    assert e.value.code == "in_use" and "Resumen" in str(e.value)


def test_pizarra_panel_y_diseno():
    from app.artifacts import kinds
    n = lambda i, t, g=None: {"id": f"n{i}", "kind": "note", "text": t, "x": 0, "y": i * 100, "w": 200, "h": 80, **({"group": g} if g else {})}      # noqa: E731
    b = {"nodes": [n(1, "Uno", "g1"), n(2, "Dos", "g1"), n(3, "Tres")], "edges": [{"id": "e1", "from": "n1", "to": "n3"}], "groups": [{"id": "g1", "label": "Ideas"}]}
    for ask, nn, ne, ng in (("borra las flechas", 3, 0, 1), ("borra el grupo Ideas", 1, 0, 0), ("quita los grupos", 3, 1, 0), ("borra la nota Dos", 2, 1, 1), ("borra toda la pizarra", 0, 0, 0)):
        c = kinds.get("whiteboard").validate(erase.resolve("whiteboard", ask, b).content)
        assert (len(c["nodes"]), len(c["edges"]), len(c["groups"])) == (nn, ne, ng), ask
    d = {"source": "a.csv", "widgets": [{"id": "w1", "kind": "stat", "title": "Total", "sql": "select 1"}, {"id": "w2", "kind": "bar", "title": "Por mes", "sql": "select 1"}, {"id": "w3", "kind": "table", "title": "Detalle", "sql": "select 1"}]}
    for ask, ids in (("borra el gráfico", ["w1", "w3"]), ("borra la tabla", ["w1", "w2"]), ("elimina el gráfico Por mes", ["w1", "w3"]), ("borra el elemento 1", ["w2", "w3"])):
        assert [w["id"] for w in erase.resolve("data", ask, d).content["widgets"]] == ids, ask
    assert not any(w["title"] for w in erase.resolve("data", "borra los títulos", d).content["widgets"])
    from app.artifacts.gen import design
    a = {"tokens": {}, "artboards": design.compose({"format": "cartel", "palette": "ciruela", "font": "sans", "pieces": [{"layout": "evento", "title": "Jazz", "subtitle": "Una noche", "details": ["21:00"], "cta": "Entradas"}]}, None, set())}
    for ask, fuera in (("borra el título", "Jazz"), ("quita el texto Entradas", "Entradas"), ("quita «Una noche»", "Una noche")):
        r = kinds.get("design").validate(erase.resolve("design", ask, a).content)["artboards"][0]
        assert fuera not in r["source"] and not any(ly.get("text") == fuera for ly in r["layers"]), ask


def test_por_la_api_sin_modelo_y_deshaciendo(entorno):  # noqa: F811
    motor, abrir = entorno
    with abrir() as c:
        a = nuevo(c, "docs", DOC)
        ev = pedir(c, a["id"], "borra el título")
        assert ev[-1]["type"] == "done" and ev[-1]["changed"] and not motor.vistos      # ni una llamada
        art = ver(c, a["id"])
        assert art["content"]["show_title"] is False and "Informe anual" not in json.dumps(art["content"]["blocks"])
        assert c.post(f"/api/art/{a['id']}/undo", json={}).status_code == 200 and ver(c, a["id"])["content"]["blocks"][0]["text"] == "Informe anual"
        assert pedir(c, a["id"], "borra las imágenes")[-1] | {"detail": ""} == {"type": "error", "code": "not_there", "detail": ""}


def test_el_modelo_puede_borrar_secciones_titulo_y_campos_y_no_puede_fingirlo(entorno):  # noqa: F811
    motor, abrir = entorno
    with abrir() as c:
        a = nuevo(c, "docs", DOC)
        motor.cola += [json.dumps({"edits": [{"action": "replace", "n": 5, "markdown": "Este párrafo se ha borrado a petición."}]}),
                       json.dumps({"edits": [{"action": "delete_section", "n": 4}], "document": ["hide_title"]})]
        assert pedir(c, a["id"], "borra la parte que habla de cuánto suben")[-1]["changed"] and len(motor.vistos) == 2
        cont = ver(c, a["id"])["content"]
        assert tipos(cont) == ["h1", "p", "t", "h2", "l", "p"] and cont["show_title"] is False
        s = nuevo(c, "slides", DECK)
        motor.cola += [json.dumps({"edits": [{"action": "clear", "n": 3, "fields": ["title", "chart"]}, {"action": "clear", "n": 1, "fields": ["notes"]}]})]
        assert pedir(c, s["id"], "borra las partes que sobran de la tercera")[-1]["changed"]
        sl = ver(c, s["id"])["content"]["slides"]
        assert sl[2] == {"layout": "section", "title": "", "source": "INE"} and "notes" not in sl[0]
