"""P7 — diseño: plantillas por formato, PNG a 1x/2x/3x, PDF de imprenta, recorte de fondo y control de diseño."""
from __future__ import annotations

import base64
import io

import pytest
from lxml import etree
from PIL import Image, ImageDraw
from pypdf import PdfReader

from app.artifacts import aci
from app.artifacts.kinds import ExportError, get
from app.artifacts.store import ArtifactStore
from app.environments import design_system as D
from app.environments import design_templates as T
from app.environments import layers
from app.vision import design_guard


def _store(tmp_path):
    return ArtifactStore(tmp_path / "arts")


@pytest.mark.parametrize("tema", D.THEME_IDS)
@pytest.mark.parametrize("preset", layers.PRESETS)
def test_plantillas_validas_y_sin_avisos(preset, tema):
    st = D.resolve(tema)
    b = T.template(preset, st)
    assert (b["width"], b["height"]) == layers.PRESETS[preset] and layers.check_layers(b["layers"]) == []
    get("design").validate({"tokens": {}, "artboards": [b]})
    etree.fromstring(b["source"])
    assert design_guard.audit_board(b) == []
    assert {"text", "icon", "badge"} <= {ly["type"] for ly in b["layers"]}


@pytest.mark.parametrize("preset", layers.PRESETS)
def test_un_texto_largo_no_se_sale(preset):
    b = T.template(preset, D.resolve(), {"title": "Una frase bastante más larga de lo que nadie pondría en una publicación pero que alguien pondrá igualmente algún día", "kicker": "Categoría con nombre largo"})
    for ly in b["layers"]:
        if ly["type"] in ("text", "badge"):
            assert ly["x"] >= 0 and ly["y"] >= 0 and ly["x"] + ly["w"] <= b["width"] + 1 and ly["y"] + ly["h"] <= b["height"] + 1, ly["name"]
    textos = [ly for ly in b["layers"] if ly["type"] == "text"]
    assert not any(p["y"] < q["y"] + q["h"] - 1 and q["y"] < p["y"] + p["h"] - 1 and p["x"] < q["x"] + q["w"] and q["x"] < p["x"] + p["w"] for i, p in enumerate(textos) for q in textos[i + 1:])


def test_campos_y_formatos_desconocidos():
    for f in (lambda: T.template("x", D.resolve()), lambda: T.template("ig_post", D.resolve(), {"html": "x"})):
        with pytest.raises(ValueError):
            f()


def test_png_a_tres_escalas_svg_y_pdf(tmp_path):
    s = _store(tmp_path)
    a = s.create("design", "Cartel", template="linkedin_card")
    for fmt, k in (("png", 1), ("png@2x", 2), ("png@3x", 3)):
        data, mime, nombre = s.export(a["id"], fmt)
        assert Image.open(io.BytesIO(data)).size == (1200 * k, 627 * k) and mime == "image/png" and nombre == ("Cartel.png" if k == 1 else f"Cartel-{k}x.png")
    assert etree.fromstring(s.export(a["id"], "svg")[0]).tag.endswith("svg")
    p = PdfReader(io.BytesIO(s.export(a["id"], "pdf-print")[0])).pages[0]
    mm = 72 / 25.4
    w = float(p.trimbox.width)
    assert abs(w - 900) < 0.1 and abs(float(p.bleedbox.width) - 900 - 6 * mm) < 0.1 and float(p.mediabox.width) > float(p.bleedbox.width)
    assert abs(float(PdfReader(io.BytesIO(s.export(a["id"], "pdf")[0])).pages[0].mediabox.width) - 900) < 0.1


def test_la_sangre_se_pinta_hasta_el_borde():
    pdfium = pytest.importorskip("pypdfium2")
    b = T.template("poster_a4", D.resolve())
    pg = pdfium.PdfDocument(layers.render_pdf([b], bleed_mm=3))[0]
    im = pg.render(scale=1).to_pil().convert("RGB")
    primario = tuple(int(D.resolve().colors["primary"][i:i + 2], 16) for i in (1, 3, 5))
    x, y = 18 + 4, im.height - 18 - 4                                       # dentro de la sangre, fuera del corte
    assert all(abs(p - q) < 6 for p, q in zip(im.getpixel((x, y)), primario, strict=True))
    assert im.getpixel((3, im.height // 2)) == (255, 255, 255)


def test_escala_demasiado_grande(tmp_path):
    s = _store(tmp_path)
    b = {**layers.board_from_size("post"), "width": 4000, "height": 4000}
    a = s.create("design", "x", {"tokens": {}, "artboards": [b]})
    with pytest.raises((ExportError, ValueError), match="píxeles"):
        s.export(a["id"], "png@3x")


def test_quitar_el_fondo_de_una_imagen_del_lienzo(tmp_path):
    im = Image.new("RGB", (120, 120), "#ffffff")
    ImageDraw.Draw(im).ellipse((30, 30, 90, 90), fill="#c0392b")
    buf = io.BytesIO()
    im.save(buf, "PNG")
    s = _store(tmp_path)
    b = {**layers.board_from_size("post"), "background": "#112233", "layers": [
        {"id": "foto", "type": "image", "x": 0, "y": 0, "w": 1080, "h": 1080, "src": "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()}]}
    a = s.create("design", "x", {"tokens": {}, "artboards": [b]})
    r = aci.cut_background(s, a["id"], aci.sections(a)[0]["id"], "foto")
    assert r["method"] == "background" and r["confident"]
    p = Image.open(io.BytesIO(s.export(a["id"], "png")[0])).convert("RGB")
    assert p.getpixel((20, 20)) == (17, 34, 51) and p.getpixel((540, 540))[0] > 180
    with pytest.raises(aci.AciError, match="no es una imagen"):
        aci.cut_background(s, a["id"], aci.sections(a)[0]["id"], "nada")
    with pytest.raises(aci.AciError):
        aci.cut_background(s, a["id"], aci.sections(a)[0]["id"], "foto", "un perro")


def test_un_icono_de_trazo_cerrado_no_se_rellena():
    """El escudo, la estrella y los demás iconos cerrados salían rellenos del azul por defecto."""
    from app.environments.layers import svg_from_board
    b = {"width": 100, "height": 100, "layers": [{"id": "i", "type": "icon", "icon": "shield", "x": 0, "y": 0, "w": 80, "h": 80, "color": "#ff0000"}]}
    svg = svg_from_board(b)
    assert "#3b5bdb" not in svg and 'fill="none" stroke="#ff0000"' in svg
