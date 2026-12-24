"""E10 · cambios en todo el proyecto y entregables hechos solo con las fuentes. El modelo es simulado; los archivos son de verdad (openpyxl, docx, pdf)."""
from __future__ import annotations

import asyncio
import base64
import io
import json
import re
import sys
from pathlib import Path

import pytest

from app.artifacts import kinds
from app.artifacts.gen import service
from app.artifacts.store import ArtifactStore
from app.environments import design_system as D
from app.environments import file_slicer as F
from app.environments import source_ground as G
from app.environments import whole_project_editor as W

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_environments_e2e import entorno  # noqa: E402, F401

OCHO = {"title": "Plan de energía", "lang": "es", "theme": {**D.to_content(D.resolve("ocean_brief")), "master": "plain"}, "slides": [
    {"layout": "title", "title": "Energía propia para la planta", "subtitle": "Comité de marzo"},
    {"layout": "agenda", "title": "Contenido", "bullets": ["Situación actual", "Propuesta de cambio"]},
    {"layout": "bullets", "title": "El gasto sube un 12 % al año", "bullets": ["Contrato fijo desde 2021", "Turno de noche sin control"], "notes": "Se cuenta con 3 ejemplos."},
    {"layout": "two_columns", "title": "Hoy y mañana", "left_title": "Hoy", "left": ["Sin control"], "right_title": "Mañana", "right": ["Control por hora"]},
    {"layout": "kpi", "title": "Tres cifras que importan", "kpis": [{"value": "30 %", "label": "Ahorro previsto"}, {"value": "6", "label": "Meses de obra"}, {"value": "4", "label": "Años de retorno"}]},
    {"layout": "chart", "title": "El consumo baja", "chart": {"kind": "bar", "categories": ["Enero", "Febrero"], "series": [{"name": "Consumo", "values": [90, 60]}]}},
    {"layout": "table", "title": "Comparación de opciones", "table": {"header": ["Opción", "Coste"], "rows": [["Compra", "12.000 €"], ["Alquiler", "300 €"]]}},
    {"layout": "timeline", "title": "Calendario previsto", "steps": [{"when": "Mes 1", "title": "Permisos"}, {"when": "Mes 3", "title": "Montaje"}]}]}


class Reescribe:
    """Devuelve cada texto con una marca. `estropea(clave, texto)` permite romper una respuesta concreta."""

    def __init__(self, estropea=None):
        self.estropea, self.vistos = estropea, []

    async def __call__(self, msgs, tokens, fmt=None, temperature=0.3, **_kw):
        p = msgs[-1]["content"]
        self.vistos.append(p)
        datos = json.loads(re.search(r"«DATOS \w+»\n(.*)\n«FIN", p, re.S).group(1))
        out = {k: self.estropea(k, v) if self.estropea and self.estropea(k, v) is not None else f"{v} EN" for k, v in datos.items()}
        return {"text": json.dumps(out, ensure_ascii=False), "truncated": False}


def pide(tmp_path, kind, contenido, ask, modelo, **body):
    st = ArtifactStore(tmp_path / "s")
    a = st.create(kind, "Prueba", contenido)

    async def va():
        return [e async for e in service.stream(st, a, service.parse_body(a, {"ask": ask, **body}), modelo, 20_000, str)]
    return st, st.get(a["id"]), asyncio.run(va()), a


# ── cambios en todo el proyecto ──
def test_traducir_ocho_diapositivas_no_toca_disenos_cifras_ni_graficos(tmp_path):
    m = Reescribe()
    st, a, ev, antes = pide(tmp_path, "slides", OCHO, "Traduce toda la presentación al inglés", m)
    assert ev[-1]["type"] == "done", ev[-1]
    ahora = st.get(a["id"])["content"]
    assert ahora["lang"] == "en" and [s["layout"] for s in ahora["slides"]] == [s["layout"] for s in OCHO["slides"]]
    assert W.same_shape({**OCHO, "lang": ""}, {**ahora, "lang": ""}) and ahora["theme"] == OCHO["theme"]
    assert ahora["slides"][5]["chart"]["series"][0]["values"] == [90, 60]
    assert all(t.text.endswith(" EN") for t in W.texts("slides", ahora))
    assert len([e for e in ev if e["type"] == "artifact.section_ready"]) == 8
    assert st.get(a["id"])["revision"] == antes["revision"] + 1                       # una sola revisión…
    assert st.step(a["id"], "undo")["content"] == OCHO                                # …y se vuelve atrás de una vez


def test_un_texto_que_pierde_la_cifra_se_pide_otra_vez_y_si_insiste_se_queda_como_estaba(tmp_path):
    m = Reescribe(lambda k, v: "Spending rises" if "12 %" in v else None)
    _st, a, ev, _ = pide(tmp_path, "slides", OCHO, "Traduce toda la presentación al inglés", m)
    fin = ev[-1]
    assert fin["type"] == "done" and {"code": "whole_left", "n": 1} in fin["notes"]
    assert any("cambian las cifras" in p for p in m.vistos)


def test_si_casi_nada_vuelve_bien_no_se_guarda_una_mezcla(tmp_path):
    st, a, ev, antes = pide(tmp_path, "slides", OCHO, "Traduce toda la presentación al inglés", Reescribe(lambda k, v: ""))
    assert ev[-1]["type"] == "error" and st.get(a["id"])["revision"] == antes["revision"]


def test_la_paleta_no_llama_al_modelo_y_se_lee(tmp_path):
    async def nadie(*_a, **_k):
        raise AssertionError("no hace falta modelo")
    st, a, ev, _ = pide(tmp_path, "slides", OCHO, "Cambia la paleta a azul oscuro en toda la presentación", nadie)
    assert ev[-1]["type"] == "done", ev[-1]
    c = st.get(a["id"])["content"]
    tema = D.from_content(c["theme"])
    assert tema.dark and c["slides"] == OCHO["slides"]
    from app.environments.color import contrast
    assert contrast(c["theme"]["primary"], c["theme"]["background"]) >= 4.5


def test_en_una_hoja_no_salen_formulas_ni_los_textos_de_los_que_dependen():
    c = {"version": 2, "active": 0, "sheets": [{"name": "Gastos", "columns": 3, "header_rows": 1, "rows": [["Tipo", "Importe", "Nota"], ["Luz", 10, "Recibo de marzo"], ["Agua", 5, ""], ["Total luz", '=SUMIF(A2:A3,"Luz",B2:B3)', ""]]}]}
    ts = [t.text for t in W.texts("sheet", c)]
    assert "Luz" not in ts and not any(t.startswith("=") for t in ts) and {"Tipo", "Recibo de marzo", "Total luz"} <= set(ts)


def test_una_pagina_cambia_sus_textos_sin_tocar_el_codigo():
    h = "<style>.a{color:red}</style><h1>Hola mundo</h1><script>const x='Hola mundo'</script><p>Precio &lt; 10 euros</p>"
    ts = W.texts("page", {"html": h})
    assert [t.text for t in ts] == ["Hola mundo", "Precio < 10 euros"]
    n = W.apply("page", {"html": h}, {t.path: t.text.replace("Hola", "Hello <b>") for t in ts})["html"]
    assert "<h1>Hello &lt;b&gt; mundo</h1>" in n and "const x='Hola mundo'" in n and "&lt; 10" in n


@pytest.mark.parametrize("ask,ejes", [("Tradúcelo al catalán", ("language",)), ("Hazlo más ejecutivo", ("level",)), ("Pon un tono más formal en todo el documento", ("tone",)), ("Make the whole deck more casual", ("tone",)),
                                      ("把整个演示文稿翻译成英语", ("language",)), ("Mach die ganze Präsentation formeller", ("tone",)), ("cambia todos los colores a verde y traduce al francés", ("language", "palette"))])
def test_se_entiende_un_cambio_global(ask, ejes):
    assert W.detect(ask, D.catalog()).axes == ejes


@pytest.mark.parametrize("ask", ["Traduce el título al inglés", "Traduce la diapositiva 3 al inglés", "Añade una diapositiva sobre costes en inglés", "Crea una presentación ejecutiva sobre energía", "¿Qué tono tiene?", "Cambia el color del título a rojo",
                                 "Haz la tabla más formal", "Resume todo el documento", "Explica mejor la parte técnica", "Mejora la presentación"])
def test_lo_que_afecta_a_una_parte_sigue_su_camino(ask):
    assert W.detect(ask, D.catalog()) is None


# ── archivos por partes ──
def libro() -> bytes:
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Enero"
    for r in [["Producto", "Unidades", "Importe"], ["Tornillos", 1200, 3450.5], ["Tuercas", 800, 1210]]:
        ws.append(r)
    for n in range(12):
        otra = wb.create_sheet(f"Archivo{n}")
        for i in range(120):
            otra.append([f"relleno{n}-{i}", i * 7 + 5000 + n, "nada que ver"])
    f = wb.create_sheet("Febrero")
    for r in [["Producto", "Unidades", "Importe"], ["Tornillos", 1500, 4312.5], ["Arandelas", 90, 77]]:
        f.append(r)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def test_de_un_excel_con_muchas_pestanas_entra_solo_lo_que_se_pide():
    s = F.read("ventas.xlsx", libro())
    assert len({x.sheet for x in s}) == 14
    e = F.select(s, "Compara los tornillos de Enero y Febrero", 2500)
    assert {"Enero", "Febrero"} <= {x.sheet for x in e} and sum(len(x.text) for x in e) <= 2500
    ene = next(x for x in e if x.sheet == "Enero")
    assert ene.ref == "ventas.xlsx!Enero!A1:C3" and ene.cells["C2"] == 3450.5 and "C Importe" in ene.text
    assert "No incluido por espacio" in F.render(e, s)


def test_un_rango_o_una_pagina_que_se_nombra_entra_siempre():
    s = F.table_slices("d.xlsx", "Datos", [["a", "b"], *[[i, i] for i in range(400)]])
    assert any(x.ref.endswith("A201:B240") for x in F.select(s, "mira las celdas A210:B212", 900))
    pag = [F.Slice(f"i.pdf p.{n}", "i.pdf", f"p. {n}", "texto " * 40, n=n) for n in range(1, 60)]
    assert [x.n for x in F.select(pag, "resume la página 37", 300)] == [37]


def test_un_pdf_se_parte_por_paginas_y_un_word_por_apartados():
    from docx import Document
    from reportlab.pdfgen import canvas
    b = io.BytesIO()
    c = canvas.Canvas(b)
    for t in ("Introduccion general", "La plantilla crece hasta 48 personas"):
        c.drawString(72, 700, t)
        c.showPage()
    c.save()
    s = F.read("C:\\docs\\informe [v2].pdf", b.getvalue())
    assert [x.ref for x in s] == ["informe v2.pdf p.1", "informe v2.pdf p.2"] and "48" in s[1].text
    d = Document()
    d.add_heading("Alcance", 1)
    d.add_paragraph("Solo la nave norte.")
    d.add_heading("Plazos", 1)
    d.add_table(1, 2).rows[0].cells[1].text = "15 de marzo"
    b = io.BytesIO()
    d.save(b)
    s = F.read("acta.docx", b.getvalue())
    assert [(x.ref, x.part) for x in s] == [("acta.docx §1", "Alcance"), ("acta.docx §2", "Plazos")] and "15 de marzo" in s[1].text


@pytest.mark.parametrize("nombre,datos", [("a.exe", b"MZ"), ("a.xlsx", b"no es un zip"), ("a.pdf", b"%PDF-roto"), ("a.csv", b"")])
def test_un_archivo_que_no_se_puede_leer_lo_dice(nombre, datos):
    with pytest.raises(F.SliceError):
        F.read(nombre, datos)


# ── citas ──
def test_cada_cifra_acaba_con_la_celda_de_la_que_sale_y_lo_inventado_se_quita():
    src = G.Sources(F.read("ventas.xlsx", libro()), [("total suma Importe Enero", 4660.5)])
    r = G.Report()
    t = G.cite_text("Los tornillos de enero sumaron 3.450,50 € [ventas.xlsx!Enero!B2]. En total fueron 4.660,5 €. El año que viene subirá un 35 %.", src, r)
    assert t == "Los tornillos de enero sumaron 3.450,50 € [ventas.xlsx!Enero!C2]. En total fueron 4.660,5 € [DuckDB]."      # la celda equivocada se corrige
    assert r.cited == 2 and len(r.dropped) == 1 and src.value("ventas.xlsx!Enero!C2") == 3450.5


def test_una_cita_que_no_existe_no_cuenta_y_una_cifra_suelta_no_se_respalda_sola():
    src = G.Sources(F.read("ventas.xlsx", libro()))
    assert not src.valid("ventas.xlsx!Marzo!B2") and src.valid("ventas.xlsx!Enero!B2")
    assert G.check("Doblaremos el equipo en 90 días [ventas.xlsx!Marzo!B2].", src)[1]


class Cita:
    """Un modelo que mezcla datos de la hoja con uno inventado."""

    def __init__(self):
        self.vistos = []

    async def __call__(self, msgs, tokens, fmt=None, temperature=0.3, **_kw):
        p = "\n".join(m["content"] for m in msgs)
        self.vistos.append(p)
        ps = (fmt or {}).get("properties") or {}
        if "t1" in ps:
            return {"text": json.dumps(dict.fromkeys(ps, "")), "truncated": False}
        if fmt is None:
            return {"text": "# Ventas\n\nLos tornillos de enero sumaron 3450,5 euros. El mercado crecerá un 77 % según los expertos.\n\n| Producto | Importe |\n|---|---|\n| Tuercas | 1210 |\n| Clavos | 999 |\n", "truncated": False}
        raise AssertionError(ps)


def test_un_documento_solo_con_mis_fuentes_lleva_citas_y_pierde_lo_inventado(tmp_path):
    adj = [{"name": "ventas.xlsx", "data": base64.b64encode(libro()).decode()}]
    m = Cita()
    st, a, ev, _ = pide(tmp_path, "docs", kinds.get("docs").templates["blank"], "Nota breve sobre las ventas de Enero", m, files=adj, grounded=True)
    assert ev[-1]["type"] == "done", ev[-1]
    md = kinds.get("docs").to_markdown(st.get(a["id"])["content"]) if hasattr(kinds.get("docs"), "to_markdown") else json.dumps(st.get(a["id"])["content"], ensure_ascii=False)
    assert "[ventas.xlsx!Enero!C2]" in md and "[ventas.xlsx!Enero!C3]" in md and "77" not in md and "Clavos" not in md
    cod = {n["code"]: n for n in ev[-1]["notes"]}
    assert cod["grounded"]["n"] == 2 and cod["grounded_dropped"]["n"] == 2
    assert "SOLO CON ESTAS FUENTES" in m.vistos[0]
    assert "[ventas.xlsx!Enero!A1:C3]" in m.vistos[0]


def test_sin_archivos_o_sin_nada_que_citar_no_se_guarda(tmp_path):
    st, a, ev, antes = pide(tmp_path, "docs", kinds.get("docs").templates["blank"], "Nota breve sobre ventas", Cita(), grounded=True)
    assert ev[-1] == {"type": "error", "code": "no_sources", "detail": ""} and st.get(a["id"])["revision"] == antes["revision"]
    st, a, ev, _ = pide(tmp_path / "b", "docs", kinds.get("docs").templates["blank"], "Nota breve sobre ventas", Cita(), grounded=True, files=[{"name": "n.txt", "text": "Receta de croquetas con leche y harina."}])
    assert ev[-1]["code"] == "ungrounded"


def test_en_las_diapositivas_la_cita_va_al_pie_y_un_grafico_con_un_punto_inventado_cae():
    from app.artifacts.gen.base import Built, Job
    from app.artifacts.gen import grounded
    src = G.Sources(F.read("ventas.xlsx", libro()))
    c = {"title": "Ventas", "lang": "es", "slides": [{"layout": "title", "title": "Ventas"},
         {"layout": "bullets", "title": "Tornillos", "bullets": ["Importe de tornillos en enero: 3.450,5 €", "Cuota de mercado: 41 %"], "source": "Cifras orientativas"},
         {"layout": "chart", "title": "Unidades", "chart": {"kind": "bar", "categories": ["Tornillos", "Tuercas"], "series": [{"name": "Unidades", "values": [1200, 801]}]}}]}
    b = Built(c)
    rep = asyncio.run(grounded.enforce(Job("slides", "create", "x", {}), b, src))
    assert [s["layout"] for s in b.content["slides"]] == ["title", "bullets"]
    assert b.content["slides"][1]["bullets"] == ["Importe de tornillos en enero: 3.450,5 €"] and b.content["slides"][1]["source"] == "Fuente: [ventas.xlsx!Enero!C2]"
    assert len(rep.dropped) == 2


def test_una_hoja_dice_de_que_celda_sale_cada_valor():
    from app.artifacts.gen.base import Built, Job
    from app.artifacts.gen import grounded
    src = G.Sources(F.read("ventas.xlsx", libro()))
    b = Built({"version": 2, "active": 0, "sheets": [{"name": "Resumen", "columns": 2, "rows": [["Producto", "Importe"], ["Tornillos enero", 3450.5], ["Clavos", 123456], ["Total", "=SUM(B2:B3)"]]}]})
    asyncio.run(grounded.enforce(Job("sheet", "create", "x", {}), b, src))
    kinds.get("sheet").validate(b.content)
    assert b.content["sheets"][0]["rows"][2][1] == "" and b.content["sheets"][0]["rows"][3][1] == "=SUM(B2:B3)"
    assert b.content["sheets"][1]["name"] == "Fuentes" and ["Resumen!B2", 3450.5, "[ventas.xlsx!Enero!C2]"] in b.content["sheets"][1]["rows"]


def test_las_acciones_del_menu_se_entienden_en_los_seis_idiomas():
    """Lo que manda el menú «+» tiene que caer en el cambio de todo el proyecto, no en una petición suelta al modelo."""
    raiz = Path(__file__).resolve().parents[1] / "frontend/src/i18n/art2"
    for idioma in ("es", "en", "ca", "de", "fr", "zh"):
        s = (raiz / f"{idioma}.js").read_text(encoding="utf-8")
        for clave, eje in (("exec", "tone"), ("warm", "tone"), ("lang", "language")):
            frase = json.loads(re.search(rf'"gen\.w_{clave}_ask": (".*?"),\n', s)[1])
            c = W.detect(frase + (("英语" if idioma == "zh" else "English") if clave == "lang" else ""), None)
            assert c and eje in c.axes, (idioma, clave, frase)


def test_un_adjunto_dice_que_lleva_dentro_y_uno_roto_se_sabe_al_adjuntarlo(entorno):  # noqa: F811
    _m, abrir = entorno
    with abrir() as cliente:
        _adjuntos(cliente)


def _adjuntos(cliente):
    r = cliente.post("/api/studio/sources", json={"name": "ventas.csv", "data": base64.b64encode(b"mes,importe\nenero,10\n").decode()})
    assert r.status_code == 200 and r.json()["parts"]
    for mal in ({"name": "x.pdf", "data": base64.b64encode(b"nada").decode()}, {"name": "x.pdf", "data": "%%%"}, {"name": "x.exe", "data": "AAAA"}, {}):
        assert cliente.post("/api/studio/sources", json=mal).status_code == 400
