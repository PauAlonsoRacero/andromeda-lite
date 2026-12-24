"""StudioCraft P4: PDF editorial y Word de verdad, comprobados abriendo los archivos."""
import copy
import io
import zipfile

import pytest

from app.artifacts import export_fidelity
from app.artifacts.store import ArtifactStore
from app.environments import design_system as D
from app.environments import docs_engine as E
from app.environments import docx_ooxml as X
from app.environments import office_chart as OC
from app.environments import pdf_ingest, typst_engine

CH = {"kind": "bar", "categories": ["T1", "T2", "T3"], "series": [{"name": "2025", "values": [12, 18.5, 21]}, {"name": "2026", "values": [14, 16, 26]}]}
SPEC = {"title": "Plan de la planta", "lang": "es", "cover": True, "theme": D.to_content(D.resolve("editorial_paper")), "blocks": [
    {"type": "paragraph", "text": "Qué cambia **a partir** de enero."},
    {"type": "heading", "level": 1, "text": "Resumen"}, {"id": "bparraf1", "type": "paragraph", "text": 'Con #import "x", [corchetes] y [un enlace](https://example.org).'},
    {"type": "footnote", "source": "bparraf1", "text": "Datos internos."}, {"type": "callout", "tone": "warning", "text": "El dato de marzo es estimado."},
    {"type": "chart", "text": "Consumo", "chart": CH}, {"type": "heading", "level": 2, "text": "Detalle"},
    {"type": "list", "ordered": True, "items": ["Primero", "Segundo"]}, {"type": "paragraph", "text": "Y luego:"}, {"type": "list", "ordered": True, "items": ["Otro primero"]},
    {"type": "table", "header": ["Línea", "Horas"], "rows": [["Corte", "120"], ["Punto", "88"]]}, {"type": "heading", "level": 1, "text": "Cierre"}, {"type": "code", "text": "a = 1", "language": "python"}]}


@pytest.fixture
def store(tmp_path):
    return ArtifactStore(tmp_path)


def exporta(store, spec, fmt):
    a = store.create("docs", spec["title"], copy.deepcopy(spec))
    data, _, _ = store.export(a["id"], fmt)
    return data, export_fidelity.take_report()


def texto_pdf(data):
    from pypdf import PdfReader
    return [p.extract_text() for p in PdfReader(io.BytesIO(data)).pages]


# ── PDF ──
@pytest.mark.parametrize("tid", D.THEME_IDS)
def test_pdf_editorial_con_portada_indice_nota_y_pie(store, tid):
    assert typst_engine.available(), "Typst es dependencia de desarrollo"
    data, rep = exporta(store, {**SPEC, "theme": D.to_content(D.resolve(tid))}, "pdf")
    pags = texto_pdf(data)
    assert "Plan de la planta" in " ".join(pags[0].split()) and "Resumen" not in pags[0]
    assert "Índice" in pags[1] and "Cierre" in pags[1]
    todo = "\n".join(pags[2:])
    assert "Datos internos" in todo and "El dato de marzo es estimado" in todo and '#import "x"' in todo and "T3" in todo
    assert pags[2].rstrip().endswith("3") and rep["verified"]


def test_pdf_sin_typst_sigue_saliendo_y_avisa(store, monkeypatch):
    monkeypatch.setattr(typst_engine, "_module", lambda: None)
    data, rep = exporta(store, SPEC, "pdf")
    assert "estimado" in "".join(texto_pdf(data)) and any("Typst" in w for w in rep["warnings"])


def test_pdf_largo_no_pierde_texto_en_los_saltos(store):
    s = copy.deepcopy(SPEC)
    s["blocks"] += [{"type": "paragraph", "text": f"Párrafo número {i}: " + "texto corrido que ocupa varias líneas y cruza páginas. " * 9} for i in range(40)]
    data, rep = exporta(store, s, "pdf")
    assert len(texto_pdf(data)) > 5 and rep["checked_texts"] > 40


@pytest.mark.parametrize("malo", ['"); #read("/etc/passwd") #("', "#sys.version", "\\u{0}", "a\\", "]]] #pagebreak()", '"', "$x$", "/* */ // @x <y>"])
def test_el_texto_nunca_es_codigo_typst(malo):
    st = D.resolve()
    src, files = E.to_typst_source({"title": malo, "blocks": [{"type": "paragraph", "text": malo}, {"type": "table", "header": [malo], "rows": [[malo]]}, {"type": "code", "text": malo}]}, st)
    pags = texto_pdf(typst_engine.compile(src, files))
    assert len(pags) == 1 and "".join(malo.split())[:6] in "".join(pags[0].split())


def test_typst_no_descarga_paquetes():
    with pytest.raises(typst_engine.TypstError, match="falta el paquete"):
        typst_engine.compile('#import "@preview/no-existe:1.0.0": *\nhola')
    with pytest.raises(typst_engine.TypstError):
        typst_engine.compile('#read("../../../../etc/passwd")')


# ── Word ──
def test_docx_con_grafico_nativo_sincronizado(store):
    data, _ = exporta(store, SPEC, "docx")
    assert X.problems(data) == []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        n = z.namelist()
        assert "word/charts/chart1.xml" in n and "word/embeddings/Microsoft_Excel_Sheet1.xlsx" in n
        assert OC.cache(z.read("word/charts/chart1.xml")) == {"kind": "bar", "categories": CH["categories"], "series": CH["series"]}
        assert OC.book(z.read("word/embeddings/Microsoft_Excel_Sheet1.xlsx"))["series"] == CH["series"]
        doc = z.read("word/document.xml").decode()
    assert "TOC \\o" in doc and "tblHeader" in doc and 'behindDoc="1"' in doc          # portada a sangre e índice, como en el PDF


def test_cambiar_un_grafico_cambia_xml_y_libro_a_la_vez(store):
    data, _ = exporta(store, SPEC, "docx")
    nuevo = {"kind": "bar", "categories": ["A", "B"], "series": [{"name": "Único", "values": [3, 4]}]}
    d2 = X.set_chart(data, 1, nuevo)
    assert X.problems(d2) == []
    with zipfile.ZipFile(io.BytesIO(d2)) as z:
        assert OC.cache(z.read("word/charts/chart1.xml"))["series"] == nuevo["series"]
        roto = X.replace_parts(data, {"word/charts/chart1.xml": z.read("word/charts/chart1.xml")})
    assert any("no coinciden" in p for p in X.problems(roto))


def test_cada_lista_numerada_empieza_en_uno(store):
    from docx import Document
    d = Document(io.BytesIO(exporta(store, SPEC, "docx")[0]))
    ids = [p._p.pPr.numPr.numId.val for p in d.paragraphs if p.style.name == "List Number"]
    assert len(ids) == 3 and ids[0] == ids[1] != ids[2]


def test_indice_de_word_es_un_campo(store):
    s = copy.deepcopy(SPEC)
    s["blocks"].insert(1, {"type": "toc"})
    data, _ = exporta(store, s, "docx")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        x = z.read("word/document.xml").decode()
    assert x.count('fldCharType="begin"') == x.count('fldCharType="end"') == 1 and "TOC" in x and X.problems(data) == []


# ── control de cambios ──
def cambia(store, fn):
    s = copy.deepcopy(SPEC)
    fn(s["blocks"])
    a, _ = exporta(store, SPEC, "docx")
    b, _ = exporta(store, s, "docx")
    return a, b, X.redline(a, b, author="Ana", date="2026-01-02T03:04:05Z")


CAMBIOS = {"palabra": lambda b: b[2].update(text='Con #import "y", [corchetes] y [un enlace](https://example.org).'), "negrita": lambda b: b[0].update(text="Qué **cambia** a partir de enero."),
           "borrar": lambda b: b.pop(8), "insertar": lambda b: b.insert(2, {"type": "paragraph", "text": "Un párrafo nuevo del todo."}), "celda": lambda b: b[10]["rows"][0].__setitem__(1, "130"),
           "fila": lambda b: b[10]["rows"].append(["Tinte", "40"]), "quitar fila": lambda b: b[10]["rows"].pop(0), "lista": lambda b: b[7]["items"].append("Tercero"),
           "tabla entera": lambda b: b.pop(10), "título": lambda b: b[1].update(text="Resumen ejecutivo")}


@pytest.mark.parametrize("que", CAMBIOS)
def test_redline_aceptar_da_lo_nuevo_y_rechazar_lo_viejo(store, que):
    a, b, r = cambia(store, CAMBIOS[que])
    assert X.problems(r) == []
    with zipfile.ZipFile(io.BytesIO(r)) as z:
        x = z.read("word/document.xml").decode()
    assert "<w:ins " in x or "<w:del " in x
    assert 'w:author="Ana"' in x and 'w:date="2026-01-02T03:04:05Z"' in x
    assert X.resolve(r, accept=True) == X.resolve(b, accept=True) and X.resolve(r, accept=False) == X.resolve(a, accept=True)
    from docx import Document
    Document(io.BytesIO(r))


def test_redline_sin_cambios_no_marca_nada(store):
    _, _, r = cambia(store, lambda b: None)
    with zipfile.ZipFile(io.BytesIO(r)) as z:
        x = z.read("word/document.xml")
    assert b"<w:ins " not in x and b"<w:del " not in x


def test_redline_marca_solo_la_palabra(store):
    from lxml import etree
    _, _, r = cambia(store, CAMBIOS["palabra"])
    with zipfile.ZipFile(io.BytesIO(r)) as z:
        root = etree.fromstring(z.read("word/document.xml"))
    assert ["".join(e.itertext()) for e in root.iter(X.q("ins"))] == ["y"] and ["".join(e.itertext()) for e in root.iter(X.q("del"))] == ["x"]


# ── lectura de PDF ──
def test_leer_un_pdf_recupera_titulos_listas_y_tablas(store):
    data, _ = exporta(store, {**SPEC, "theme": {}, "cover": False}, "pdf")
    r = pdf_ingest.read(data)
    b = r["blocks"]
    assert r["engine"] == "pdfplumber"
    assert {"Resumen", "Detalle", "Cierre"} <= {x["text"] for x in b if x["type"] == "heading"}
    t = next(x for x in b if x["type"] == "table" and x["header"][0] == "Línea")
    assert t["rows"] == [["Corte", "120"], ["Punto", "88"]]


def test_importar_pdf_usa_la_estructura(store):
    from app.artifacts.importers import import_file
    data, _ = exporta(store, {**SPEC, "theme": {}, "cover": False}, "pdf")
    r = import_file("plan.pdf", data)
    assert any(b["type"] == "heading" for b in r["content"]["blocks"]) and any(b["type"] == "table" for b in r["content"]["blocks"])


def test_dos_columnas_se_leen_en_orden(tmp_path):
    from reportlab.pdfgen import canvas
    b = io.BytesIO()
    c = canvas.Canvas(b, pagesize=(600, 800))
    c.setFont("Helvetica", 10)
    for i in range(30):
        c.drawString(40, 720 - i * 14, f"izquierda {i} con algo de texto")
        c.drawString(330, 720 - i * 14, f"derecha {i} con algo de texto")
    c.save()
    t = " ".join(x.get("text", "") for x in pdf_ingest.read(b.getvalue())["blocks"])
    assert t.index("izquierda 29") < t.index("derecha 0")


@pytest.mark.parametrize("datos", [b"", b"%PDF-1.4 roto", b"hola" * 100])
def test_pdf_roto_no_tumba_la_lectura(datos):
    assert pdf_ingest.read(datos) is None


# ── html y md ──
def test_html_y_markdown_llevan_nota_y_grafico(store):
    h = exporta(store, SPEC, "html")[0].decode()
    assert "<svg" in h and "<aside style" in h and "--primary:#" in h
    m = exporta(store, SPEC, "md")[0].decode()
    assert "> El dato de marzo es estimado." in m and "| T1 | 12 | 14 |" in m
