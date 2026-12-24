"""A2 — ART2-002/003/014/019/032: fidelidad de exportación y Slides. Temporales, sin red, sin modelo."""
import base64
import io
import json
import zipfile

import pytest

from app.artifacts import artifact_package as ap
from app.artifacts import export_fidelity, export_map
from app.artifacts.kinds import ExportError, board, design, docs, slides
from app.artifacts.store import ArtifactStore
from app.share.package import ShareError


def _png(color=(200, 30, 30), size=(40, 30)) -> bytes:
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", size, color).save(b, "PNG")
    return b.getvalue()


def _uri(raw: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(raw).decode()


def _store(tmp_path) -> ArtifactStore:
    return ArtifactStore(tmp_path / "art")


def _pdf_text(data: bytes) -> str:
    return export_fidelity.extract_text("pdf", data)


# ── ART2-002 ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
def _deck():
    title = ("Título de ciento veinte caracteres " * 4)[:120]
    bullets = [f"Viñeta {i}: " + ("palabra larga de relleno " * 7)[:140] for i in range(8)]
    rows = [[f"r{r}c{c} dato" for c in range(6)] for r in range(20)]
    return {"title": "Demo", "theme": dict(slides.THEMES["claro"]), "slides": [
        {"layout": "bullets", "title": title, "bullets": bullets},
        {"layout": "table", "title": "Tabla", "table": {"header": [f"H{c}" for c in range(6)], "rows": rows}},
        {"layout": "chart", "title": "Gráfico", "chart": {"kind": "bar", "categories": ["Alfa", "Beta", "Gamma"], "series": [{"name": "Ventas", "values": [1, 2, 3]}]}},
    ]}


def test_pdf_titulo_120_vinetas_tabla_20x6_y_grafico_estan_en_el_texto(tmp_path):
    spec = _deck()
    data, mime, _ = slides.Slides().export({"content": spec, "title": "d"}, "pdf", tmp_path)
    got = export_map.norm(_pdf_text(data))
    for t in export_map.source_texts("slides", spec):
        assert export_map.norm(t) in got, t          # todo presente (ninguna reducción silenciosa)
    rep = export_fidelity.take_report()
    assert rep["verified"] and rep["pages"] >= 3
    for gt in ("Alfa", "Beta", "Gamma", "Ventas"):
        assert gt in _pdf_text(data)                  # el gráfico se dibuja (antes no)


def test_pdf_pagina_y_declara_cuando_no_cabe(tmp_path):
    spec = {"title": "D", "slides": [{"layout": "table", "title": "T", "table": {"header": ["a", "b"], "rows": [[f"fila {i} " + "x" * 70, "y"] for i in range(12)]}},
                                       {"layout": "two_columns", "title": "C", "left": ["l" * 130] * 6, "right": ["r"] * 6}]}
    data, _, _ = slides.Slides().export({"content": spec, "title": "d"}, "pdf", tmp_path)
    rep = export_fidelity.take_report()
    assert rep["pages"] >= 2
    if rep["pages"] > 2:
        assert any("continúa" in w for w in rep["warnings"])
    assert "fila 11" in _pdf_text(data)


def test_pdf_detecta_perdida_de_texto(tmp_path, monkeypatch):
    from app.artifacts import slide_pdf
    spec = _deck()
    monkeypatch.setattr(slide_pdf, "wrap", lambda text, font, size, width: [str(text)[:5]])      # un renderizador que recorta
    with pytest.raises(ExportError, match="perdió texto"):
        slide_pdf.render(spec)


def test_palabra_larga_se_parte_no_se_pierde():
    from app.artifacts import slide_pdf
    ln = slide_pdf.wrap("A" * 300, "Helvetica", 20, 300)
    assert len(ln) > 1 and "".join(ln) == "A" * 300


# ── ART2-003 ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
def _doc_all():
    return {"title": "Todo", "show_title": True, "blocks": [
        {"type": "heading", "level": 1, "text": "Encabezado"}, {"type": "paragraph", "text": "Texto con **negrita** y [enlace](https://x.test/a)"},
        {"type": "code", "text": "print('hola')", "language": "python"},
        {"type": "list", "items": ["uno", {"text": "dos", "level": 1}, {"text": "hecho", "checked": True}]},
        {"type": "table", "header": ["A", "B"], "rows": [["1", "x|y"], ["2", "z"]]},
        {"type": "table", "rows": [["sin", "cabecera"]]},
        {"type": "image", "path": "f.png", "alt": "mi foto"}, {"type": "page_break"}, {"type": "paragraph", "text": "final"}]}


def test_documento_con_todos_los_bloques_conserva_o_declara(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "f.png").write_bytes(_png())
    spec = _doc_all()
    k = docs.Docs()
    for fmt in ("md", "html", "docx", "pdf"):
        data, _, _ = k.export({"content": spec, "title": "t"}, fmt, tmp_path)
        rep = export_fidelity.take_report()
        assert rep["verified"] and rep["fingerprint"]["images"] == 1 and rep["fingerprint"]["tables"] == 2
        got = export_map.norm(export_fidelity.extract_text(fmt, data))
        for t in ("sin", "cabecera", "x|y", "hecho", "final"):
            assert export_map.norm(t) in got, (fmt, t)
        if fmt == "html":
            assert b"data:image/png;base64," in data and any("niveles" in d for d in rep["declared"])
        if fmt == "md":
            assert b"![mi foto](assets/f.png)" in data and rep["warnings"]
    from docx import Document
    assert len(Document(io.BytesIO(k.export({"content": spec, "title": "t"}, "docx", tmp_path)[0])).inline_shapes) == 1


def test_imagen_ausente_se_avisa_y_ruta_fuera_no_se_lee(tmp_path):
    spec = {"title": "t", "blocks": [{"type": "image", "path": "../../etc/x.png", "alt": "a"}, {"type": "paragraph", "text": "p"}]}
    (tmp_path / "assets").mkdir()
    data, _, _ = docs.Docs().export({"content": spec, "title": "t"}, "html", tmp_path)
    rep = export_fidelity.take_report()
    assert b"data:image" not in data and rep["warnings"]
    _, _, _ = docs.Docs().export({"content": spec, "title": "t"}, "docx", tmp_path)
    assert any("no encontrada" in w for w in export_fidelity.take_report()["warnings"])


def test_huella_estable_y_sensible_al_contenido():
    a = export_map.fingerprint("docs", _doc_all())
    assert a == export_map.fingerprint("docs", _doc_all())
    b = _doc_all()
    b["blocks"][0]["text"] = "otro"
    assert export_map.fingerprint("docs", b)["text_sha256"] != a["text_sha256"]
    assert export_map.state("docs", "image", "md") == export_map.OK and export_map.state("slides", "notes", "pdf") == export_map.OMITTED


def test_campos_ocultos_por_el_layout_se_declaran(tmp_path):
    spec = {"title": "t", "slides": [{"layout": "quote", "title": "Q", "quote": "frase", "bullets": ["resto de otro diseño"]}]}
    slides.Slides().export({"content": spec, "title": "t"}, "pptx", tmp_path)
    assert any("no muestra" in d for d in export_fidelity.take_report()["declared"])


# ── ART2-014 ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_veinte_diapositivas_con_imagen_no_multiplican_el_historial(tmp_path):
    st = _store(tmp_path)
    raw = _png(size=(300, 200))
    uri = _uri(raw)
    spec = {"title": "Imágenes", "theme": dict(slides.THEMES["oscuro"]), "slides": [{"layout": "image", "title": f"D{i}", "image": uri} for i in range(20)]}
    with_uri = slides.history_cost(spec)
    art = st.create("slides", "Imágenes", spec)
    aid = art["id"]
    new, moved = slides.externalize_images(art["content"], lambda n, b: st.add_asset(aid, n, b))
    assert moved == 20 and len(st.get(aid)["assets"]) == 1                      # misma imagen = un activo
    ref_cost = slides.history_cost(new)
    assert ref_cost < with_uri / 5
    a2 = st.patch(aid, art["revision"], [{"op": "add", "path": "/title", "value": "Imágenes 2"}])
    st.validate_content = None
    kinds_slides = slides.Slides()
    kinds_slides.validate(new)
    data, _, _ = kinds_slides.export({"content": new, "title": "x"}, "pptx", st._d(aid))                # noqa: SLF001
    assert export_fidelity.take_report()["verified"]
    pdf, _, _ = kinds_slides.export({"content": new, "title": "x"}, "pdf", st._d(aid))                  # noqa: SLF001
    assert len(export_fidelity.extract_text("pdf", pdf)) > 0 and a2


def test_activo_con_hash_distinto_se_rechaza(tmp_path):
    st = _store(tmp_path)
    art = st.create("slides", "x", {"title": "x", "slides": [{"layout": "image", "title": "i", "image": _uri(_png())}]})
    new, _ = slides.externalize_images(art["content"], lambda n, b: st.add_asset(art["id"], n, b))
    name = new["slides"][0]["image_ref"]["asset"]
    (st._d(art["id"]) / "assets" / name).write_bytes(_png((1, 2, 3)))                                      # noqa: SLF001
    for fmt in ("pptx", "pdf", "html"):
        with pytest.raises(ExportError):
            slides.Slides().export({"content": new, "title": "x"}, fmt, st._d(art["id"]))                  # noqa: SLF001


def test_patron_maestro_en_pptx_pdf_html(tmp_path):
    spec = slides.from_outline("Charla", [{"title": "Uno", "bullets": ["a", "b"]}], theme="sobrio")
    assert spec["theme"]["master"] == "sobrio"
    from pptx import Presentation
    data, _, _ = slides.Slides().export({"content": spec, "title": "c"}, "pptx", tmp_path)
    txt = export_fidelity.extract_text("pptx", data)
    assert "Charla · 2/2" in txt and "Charla · 1/2" not in txt              # pie en contenido, no en portada
    html, _, _ = slides.Slides().export({"content": spec, "title": "c"}, "html", tmp_path)
    assert b"m-bottom" in html and b"<script" not in html
    plain = {"title": "p", "slides": [{"layout": "bullets", "title": "t", "bullets": ["x"]}]}
    d2, _, _ = slides.Slides().export({"content": plain, "title": "p"}, "pptx", tmp_path)
    assert "p · 1/1" not in export_fidelity.extract_text("pptx", d2) and Presentation(io.BytesIO(d2))


# ── ART2-032 ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_pizarra_texto_300_grupos_y_formas(tmp_path):
    txt = " ".join(f"palabra{i}" for i in range(40))[:300]
    c = {"nodes": [{"id": "n1", "kind": "note", "text": txt, "x": 0, "y": 0, "w": 180, "h": 80, "group": "g1"},
                   {"id": "n2", "kind": "shape", "shape": "diamond", "text": "decide", "x": 300, "y": 0, "w": 120, "h": 90, "group": "g1"},
                   {"id": "n3", "kind": "text", "text": "suelto", "x": -50, "y": 200, "w": 100, "h": 30}],
         "edges": [{"id": "e1", "from": "n1", "to": "n2", "label": "sí"}], "groups": [{"id": "g1", "label": "Grupo uno"}, {"id": "g2", "label": "vacío"}]}
    k = board.Board()
    svg, _, _ = k.export({"content": c, "title": "p"}, "svg", tmp_path)
    got = export_map.norm(export_fidelity.extract_text("svg", svg))
    assert export_map.norm(txt) in got and "Grupouno" in got and "<polygon" in svg.decode() and "marker-end" in svg.decode()
    rep = export_fidelity.take_report()
    assert any("más altos" in d for d in rep["declared"]) and any("vacíos" in d or "g2" in d for d in rep["declared"])
    png, _, _ = k.export({"content": c, "title": "p"}, "png", tmp_path)
    assert png[:4] == b"\x89PNG"
    html, _, _ = k.export({"content": c, "title": "p"}, "html", tmp_path)
    ap.assert_self_contained(html)


def _design():
    lay = {"id": "t", "type": "text", "name": "t", "x": 10, "y": 10, "w": 300, "h": 60, "text": "Hola", "fontSize": 24, "fontWeight": "bold", "color": "#111111", "align": "left"}
    from app.artifacts.kinds import design_layers as dl
    b1 = {"id": "a1", "name": "A", "kind": "svg", "width": 400, "height": 300, "background": "#ffffff", "layers": [lay]}
    b1["source"] = dl.svg_from_board(b1)
    b2 = dict(b1, id="a2")
    b2["source"] = dl.svg_from_board(b2)
    b3 = {"id": "a3", "name": "H", "kind": "html", "width": 300, "height": 200, "source": "<div><p>Tarjeta HTML</p></div>"}
    return {"tokens": {}, "artboards": [b1, b2, b3]}


def test_diseno_zip_con_todos_los_artboards_y_aviso_html(tmp_path):
    c = _design()
    design.Design().validate(c)
    data, mime, _ = design.Design().export({"content": c, "title": "d"}, "zip", tmp_path)
    rep = export_fidelity.take_report()
    names = set(zipfile.ZipFile(io.BytesIO(data)).namelist())
    assert {"a1.png", "a2.png", "a3.html", "a1.svg", "manifest.json", "LEEME-exportacion.txt", "todos.pdf"} <= names
    assert any("a3" in d and "SIN PNG" in d for d in rep["declared"])
    png, _, _ = design.Design().export({"content": c, "title": "d"}, "png", tmp_path)
    assert any("solo se exportó" in d for d in export_fidelity.take_report()["declared"])
    design.Design().export({"content": c, "title": "d"}, "pdf", tmp_path)
    assert any("a3" in d for d in export_fidelity.take_report()["declared"])


# ── ART2-019 ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
def _key(tmp_path):
    from app.share import package as pk
    return pk.load_or_create_key(tmp_path / "k.pem")


def test_paquete_firmado_ida_y_vuelta_y_un_byte_alterado_falla(tmp_path):
    st = _store(tmp_path)
    art = st.create("slides", "Con imagen", {"title": "x", "slides": [{"layout": "image", "title": "i", "image": _uri(_png())}]})
    new, _ = slides.externalize_images(art["content"], lambda n, b: st.add_asset(art["id"], n, b))
    st.patch(art["id"], art["revision"], [{"op": "set", "path": "/slides/0", "value": new["slides"][0]}])
    key = _key(tmp_path)
    pkg = ap.build_from_store(st, art["id"], key=key)
    imp = ap.inspect(pkg)
    assert imp["signature"] == "valid" and imp["untrusted"] and list(imp["assets"]) == [new["slides"][0]["image_ref"]["asset"]]
    st2 = ArtifactStore(tmp_path / "otro")
    r = ap.import_into(st2, pkg)
    assert r["artifact"]["id"] != art["id"] and r["artifact"]["title"].endswith("(importado)") and r["untrusted"]
    assert len(r["artifact"]["assets"]) == 1
    for pos in (len(pkg) // 2, 40, len(pkg) - 30):
        bad = bytearray(pkg)
        bad[pos] ^= 0x01
        with pytest.raises(ShareError):
            ap.inspect(bytes(bad))
    enc = ap.build_from_store(st, art["id"], key=key, password="contraseña-larga")
    assert ap.inspect(enc, "contraseña-larga")["type"] == "slides"
    with pytest.raises(ShareError):
        ap.inspect(enc, "otra-contraseña-x")


def test_paquete_rechaza_contenido_hostil_y_mezcla_con_chat(tmp_path):
    from app.share import package as pk
    hostile = {"artboards": [{"id": "a1", "kind": "html", "width": 100, "height": 100, "source": "<script>alert(1)</script>"}]}
    man_art = {"id": "i", "type": "design", "content": hostile}
    blobs = {"artifact.json": json.dumps(man_art).encode(), "provenance.json": b"{}"}
    man = {"format": pk.FORMAT, "kind": "artifact", "files": {n: __import__("hashlib").sha256(d).hexdigest() for n, d in blobs.items()}}
    raw = pk.sign_and_zip(man, blobs, _key(tmp_path))
    with pytest.raises(ShareError, match="rechazado"):
        ap.inspect(raw)
    with pytest.raises(ShareError):
        pk.inspect(raw)                                                    # un paquete de artefacto no se abre como chat


def test_html_autocontenido_sin_peticiones_externas(tmp_path):
    with pytest.raises(ExportError):
        ap.assert_self_contained('<html><head><meta http-equiv="Content-Security-Policy" content="default-src \'none\'"></head><body><img src="https://e.test/x.png"></body></html>')
    with pytest.raises(ExportError):
        ap.assert_self_contained("<html><body><p>sin csp</p></body></html>")
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "f.png").write_bytes(_png())
    art = {"type": "docs", "title": "t", "content": _doc_all()}
    data, ws = ap.standalone_html(art, tmp_path)
    s = data.decode()
    assert "default-src 'none'" in s and "<script" not in s and "src=\"http" not in s
    d, _ = ap.standalone_html({"type": "design", "title": "d", "content": _design()}, tmp_path)
    ap.assert_self_contained(d)
