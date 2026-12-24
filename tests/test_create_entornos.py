"""Crear → editar → exportar (entrada «Crear» de Artefactos y del «+» del chat): documento tipo Word, presentación, diseño
tipo Canva y hoja. Los parches son los mismos que mandan los editores (docmodel.js, slidemodel.js, designmodel.js) y cada
exportación se reabre con su librería (python-docx, python-pptx, pypdf, Pillow, lxml, openpyxl)."""
import base64
import io
import re
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
PNG_1x1 = "data:image/png;base64," + base64.b64encode(bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000b49444154789c63f80f040009fb03fdfb5e6b2b0000000049454e44ae426082")).decode()   # PNG válido (CRC correcto): ART2-014 verifica la imagen al externalizarla


@pytest.fixture
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    (tmp_path / "ws").mkdir()
    from app import create_app
    app = create_app()
    with TestClient(app, base_url="http://127.0.0.1:8771", headers={"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"}) as c:
        yield c


def _crear(c, tipo, plantilla):
    r = c.post("/api/art", json={"type": tipo, "title": "Prueba", "template": plantilla})
    assert r.status_code == 200, r.text
    return r.json()


def _parche(c, a, ops):
    r = c.post(f"/api/art/{a['id']}/patch", json={"base_revision": a["revision"], "ops": ops})
    assert r.status_code == 200, r.text
    return {**a, **r.json()}


def _export(c, a, fmt):
    r = c.get(f"/api/art/{a['id']}/export", params={"fmt": fmt})
    assert r.status_code == 200, (fmt, r.text[:300])
    return r.content


def test_documento_word_crear_editar_exportar_docx_y_pdf(client):
    a = _crear(client, "docs", "blank")
    bloques = [{"type": "heading", "level": 1, "text": "Informe trimestral"},
               {"type": "paragraph", "text": "Texto con **negrita** y *cursiva*."},
               {"type": "list", "ordered": False, "items": ["uno", "dos"]},
               {"type": "table", "header": ["Mes", "Ventas"], "rows": [["Enero", "10"], ["Febrero", "12"]]},
               {"type": "code", "text": "print('hola')"}]
    a = _parche(client, a, [{"op": "set", "path": "/blocks", "value": bloques}])                       # lo que manda DocsEnv al guardar
    from docx import Document
    d = Document(io.BytesIO(_export(client, a, "docx")))
    textos = "\n".join(p.text for p in d.paragraphs)
    assert "Informe trimestral" in textos and "negrita" in textos and "dos" in textos
    assert d.tables and d.tables[0].cell(1, 1).text == "10"
    from pypdf import PdfReader
    assert "Informe trimestral" in PdfReader(io.BytesIO(_export(client, a, "pdf"))).pages[0].extract_text()


def test_presentacion_crear_editar_exportar_pptx_y_pdf(client):
    a = _crear(client, "slides", "blank")
    ops = [{"op": "add", "path": "/slides/0/title", "value": "Mi charla"},
           {"op": "add", "path": "/slides/1", "value": {"layout": "bullets", "title": "Puntos", "bullets": ["Primero", "Segundo"]}},
           {"op": "add", "path": "/slides/2", "value": {"layout": "two_columns", "title": "Comparación", "left": ["A"], "right": ["B"]}},
           {"op": "add", "path": "/slides/3", "value": {"layout": "image", "title": "Foto"}},
           {"op": "add", "path": "/slides/3/image", "value": PNG_1x1},
           {"op": "add", "path": "/slides/1/notes", "value": "Notas del orador"},
           {"op": "add", "path": "/theme", "value": {"primary": "#74C0FC", "background": "#111827", "text": "#F3F4F6"}}]
    a = _parche(client, a, ops)
    a = _parche(client, a, [{"op": "move_slide", "from": 2, "to": 1}])
    assert [s["title"] for s in a["content"]["slides"]] == ["Mi charla", "Comparación", "Puntos", "Foto"]
    a = _parche(client, a, [{"op": "add", "path": "/slides/4", "value": {"layout": "section", "title": "Fin"}}])
    a = _parche(client, a, [{"op": "remove", "path": "/slides/4"}])                                    # borrar
    from pptx import Presentation
    p = Presentation(io.BytesIO(_export(client, a, "pptx")))
    assert len(p.slides) == 4
    assert any("Primero" in sh.text_frame.text for sh in p.slides[2].shapes if sh.has_text_frame)
    from pypdf import PdfReader
    assert len(PdfReader(io.BytesIO(_export(client, a, "pdf"))).pages) == 4


def test_presentacion_rechaza_lo_que_el_esquema_no_admite(client):
    a = _crear(client, "slides", "blank")
    r = client.post(f"/api/art/{a['id']}/patch", json={"base_revision": a["revision"], "ops": [{"op": "add", "path": "/slides/0/image", "value": "data:text/html;base64,PHNjcmlwdD4="}]})
    assert r.status_code == 400
    r = client.post(f"/api/art/{a['id']}/patch", json={"base_revision": a["revision"], "ops": [{"op": "remove", "path": "/slides/0"}]})
    assert r.status_code == 200 and r.json()["content"]["slides"] == []                                # 1.2: vacía es un estado válido (entorno sin empezar)


@pytest.mark.parametrize("plantilla,tam", [("post", (1080, 1080)), ("historia", (1080, 1920)), ("a4", (794, 1123)), ("presentacion", (1920, 1080))])
def test_diseno_plantillas_de_tamano(client, plantilla, tam):
    a = _crear(client, "design", plantilla)
    b = a["content"]["artboards"][0]
    assert (b["width"], b["height"]) == tam and isinstance(b["layers"], list)


def test_diseno_canva_capas_regenera_svg_y_exporta_png_svg_pdf(client):
    a = _crear(client, "design", "post")
    n = len(a["content"]["artboards"][0]["layers"])
    ops = [{"op": "add", "path": f"/artboards/0/layers/{n}", "value": {"id": "rect-1", "type": "rect", "name": "Caja", "x": 100, "y": 100, "w": 300, "h": 200, "fill": "#ff0000", "radius": 20}},
           {"op": "add", "path": f"/artboards/0/layers/{n + 1}", "value": {"id": "text-1", "type": "text", "x": 100, "y": 400, "w": 800, "h": 80, "text": "Hola <mundo>", "fontSize": 64, "color": "#000000", "align": "center", "font": "serif", "fontWeight": "bold"}},
           {"op": "add", "path": f"/artboards/0/layers/{n + 2}", "value": {"id": "image-1", "type": "image", "x": 0, "y": 0, "w": 50, "h": 50, "src": PNG_1x1}},
           {"op": "add", "path": "/artboards/0/background", "value": "#fafafa"}]
    a = _parche(client, a, ops)
    a = _parche(client, a, [{"op": "add", "path": f"/artboards/0/layers/{n}/x", "value": 150}])       # arrastrar (designmodel.opsProps)
    capa = a["content"]["artboards"][0]["layers"][n]
    a = _parche(client, a, [{"op": "remove", "path": f"/artboards/0/layers/{n}"}, {"op": "add", "path": f"/artboards/0/layers/{n + 1}", "value": capa}])   # traer delante
    src = a["content"]["artboards"][0]["source"]
    assert 'x="150"' in src and "Hola &lt;mundo&gt;" in src and "#fafafa" in src and "<script" not in src
    assert src.index('fill="#ff0000"') > src.index("Hola")                                           # el rectángulo ahora va encima
    from lxml import etree
    etree.fromstring(_export(client, a, "svg"))
    from PIL import Image
    im = Image.open(io.BytesIO(_export(client, a, "png")))
    assert im.size == (1080, 1080)
    from pypdf import PdfReader
    assert len(PdfReader(io.BytesIO(_export(client, a, "pdf"))).pages) == 1


def test_diseno_nueva_mesa_y_rechazos(client):
    a = _crear(client, "design", "post")
    mesa = {"id": "a2", "name": "Historia", "kind": "svg", "width": 1080, "height": 1920, "background": "#ffffff", "layers": [], "source": '<svg xmlns="http://www.w3.org/2000/svg"/>'}
    a = _parche(client, a, [{"op": "add", "path": "/artboards/1", "value": mesa}])                    # DesignEnv.addBoard
    assert a["content"]["artboards"][1]["source"].startswith("<svg") and 'width="1080"' in a["content"]["artboards"][1]["source"]
    malo = [{"op": "add", "path": "/artboards/0/layers/0/fill", "value": "red; background:url(x)"}]
    assert client.post(f"/api/art/{a['id']}/patch", json={"base_revision": a["revision"], "ops": malo}).status_code == 400
    malo = [{"op": "add", "path": "/artboards/0/layers/9", "value": {"id": "i", "type": "image", "x": 0, "y": 0, "w": 1, "h": 1, "src": "https://x.y/z.png"}}]
    assert client.post(f"/api/art/{a['id']}/patch", json={"base_revision": a["revision"], "ops": malo}).status_code == 400


def test_hoja_crear_editar_exportar_xlsx_y_csv(client):
    a = _crear(client, "sheet", "vacia")
    r = client.post(f"/api/art/{a['id']}/patch", json={"base_revision": a["revision"], "ops": [
        {"op": "cell_set", "ref": "A1", "value": 2}, {"op": "cell_set", "ref": "A2", "value": 3},
        {"op": "cell_set", "ref": "A3", "value": "=SUM(A1:A2)"}]})
    assert r.status_code == 200, r.text
    a = {**a, **r.json()}
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(_export(client, a, "xlsx")))
    assert wb.active["A1"].value in (2, "2")
    assert _export(client, a, "csv").decode("utf-8").splitlines()[0].startswith("2")


def test_la_entrada_crear_esta_en_artefactos_y_en_el_mas_del_chat():
    """La entrada «Crear» no depende del chat: mosaicos en Artefactos y opciones en el «+», que abren el estudio."""
    ap = (RAIZ / "frontend/src/components/ArtifactsPanel.jsx").read_text(encoding="utf-8")
    ch = (RAIZ / "frontend/src/components/Chat.jsx").read_text(encoding="utf-8")
    st = (RAIZ / "frontend/src/components/ArtifactStudio.jsx").read_text(encoding="utf-8")
    store = (RAIZ / "frontend/src/stores/artifactCreate.js").read_text(encoding="utf-8")
    assert "CREATE_ENTRIES" in ap and "requestCreate(" in ap and "art-create" in ap
    assert "requestCreate(" in ch and "plus-create-" in ch
    assert "takePendingCreate()" in st
    for tipo in ("docs", "slides", "sheet", "design"):
        assert re.search(rf"type: '{tipo}'", store)
