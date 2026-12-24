"""1.2 · marca desde un archivo, gráfico de cascada, encargo de imagen, paquete de entrega y piezas atadas a su hoja."""
from __future__ import annotations

import io
import re
import zipfile

import pytest

from app.artifacts import kinds, project_sync
from app.artifacts.store import ArtifactStore
from app.environments import brand_kit, chart_forge, office_chart
from app.environments import design_system as D
from app.environments.visual_brief import VisualBriefCompiler, compile_brief, size_for


# ── marca ──
def archivo_de_empresa(ext="pptx", primario="7A1FA2", con_logo=True) -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    logo = io.BytesIO()
    Image.new("RGBA", (240, 80), "#7a1fa2").save(logo, "PNG")
    if ext == "pptx":
        from pptx import Presentation
        from pptx.util import Inches
        p = Presentation()
        if con_logo:
            sp = p.slides.add_slide(p.slide_layouts[6]).shapes.add_picture(io.BytesIO(logo.getvalue()), 0, 0, Inches(1))
            m = p.slide_master
            _, rid = m.part.get_or_add_image_part(io.BytesIO(logo.getvalue()))
            assert rid and sp
        p.save(buf)
    else:
        from docx import Document
        Document().save(buf)
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(buf.getvalue())) as z, zipfile.ZipFile(out, "w") as w:
        for i in z.infolist():
            d = z.read(i)
            if re.search(r"theme/theme1\.xml$", i.filename):
                t = d.decode()
                t = re.sub(r"(<a:accent1>).*?(</a:accent1>)", rf'\1<a:srgbClr val="{primario}"/>\2', t, flags=re.S)
                t = re.sub(r"(<a:accent2>).*?(</a:accent2>)", r'\1<a:srgbClr val="00897B"/>\2', t, flags=re.S)
                t = re.sub(r'(<a:majorFont>\s*<a:latin typeface=")[^"]*', r"\1Garamond", t)
                d = t.encode()
            w.writestr(i, d)
    return out.getvalue()


@pytest.mark.parametrize("ext", ["pptx", "docx"])
def test_la_marca_sale_del_archivo_y_se_puede_guardar(ext, tmp_path):
    r = brand_kit.extract(archivo_de_empresa(ext), name="Acme")
    b = r["brand"]
    assert b["colors"]["primary"] == "#7a1fa2" and b["fonts"]["heading"] == "Georgia" and not r["warnings"]
    assert ("logo" in b) is (ext == "pptx")
    assert D.BrandStore(tmp_path).put(b)["name"] == "Acme"
    assert D.resolve(b["theme"], b).colors["primary"] == "#7a1fa2"


def test_una_marca_palida_se_oscurece_y_se_dice():
    r = brand_kit.extract(archivo_de_empresa(primario="FFE082"))
    assert "primary" in r["adjusted"] and D.validate_brand(r["brand"])


def test_archivos_que_no_valen_se_rechazan_con_un_motivo():
    vacio = io.BytesIO()
    with zipfile.ZipFile(vacio, "w") as z:
        z.writestr("a.txt", "x")
    for malo in (b"no soy un zip", vacio.getvalue()):
        with pytest.raises(ValueError):
            brand_kit.extract(malo)


# ── gráficos ──
CASCADA = {"kind": "waterfall", "categories": ["2024", "Ventas", "Costes", "2025"], "series": [{"name": "k€", "values": [1000, 250, -100, 1150]}]}


def test_la_cascada_distingue_total_subida_y_bajada():
    ps = chart_forge.waterfall(CASCADA["categories"], CASCADA["series"][0]["values"])
    assert [p["kind"] for p in ps] == ["total", "up", "down", "total"] and ps[2]["start"] == 1250 and ps[2]["end"] == 1150
    assert chart_forge.waterfall(["a", "b", "c"], [10, 5, 9])[-1]["kind"] == "up"        # 9 no es la suma: es otra variación
    assert chart_forge.stacked(["a", "b"], [10, -30]) is None


def test_la_cascada_es_un_grafico_nativo_en_powerpoint_y_word(tmp_path):
    st = ArtifactStore(tmp_path)
    c = {**kinds.get("slides").templates["blank"], "title": "T", "theme": {**D.to_content(D.resolve("ocean_brief")), "master": "plain"},
         "slides": [{"layout": "chart", "title": "De 2024 a 2025", "chart": CASCADA}]}
    a = st.create("slides", "T", c)
    data, _, _ = kinds.get("slides").export(a, "pptx", st.folder(a["id"]))
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        x = next(z.read(n) for n in z.namelist() if office_chart.CHART_PART.match(n))
    assert b'grouping val="stacked"' in x and len(office_chart.cache(x)["series"]) == 4
    kinds.get("slides").export(a, "pdf", st.folder(a["id"]))
    d = st.create("docs", "D", {"title": "D", "theme": D.to_content(D.resolve("ocean_brief")), "blocks": [{"type": "chart", "text": "Paso a paso", "chart": CASCADA}]})
    assert kinds.get("docs").export(d, "docx", st.folder(d["id"]))[0]


@pytest.mark.parametrize("kind", chart_forge.KINDS)
def test_los_graficos_sueltos_salen_a_300_ppp_y_con_los_colores_de_la_marca(kind):
    from PIL import Image
    marca = {"name": "M", "theme": "ocean_brief", "colors": {"primary": "#7a1fa2"}, "fonts": {}}
    st = D.resolve("ocean_brief", marca)
    im = Image.open(io.BytesIO(chart_forge.chart_png({**CASCADA, "kind": kind}, st, width_cm=8, height_cm=4.2)))
    assert round(im.info["dpi"][0]) == 300 and abs(im.width - 8 / 2.54 * 300) < 3
    assert (0x7A, 0x1F, 0xA2) in {c for _, c in im.convert("RGB").getcolors(1 << 24)}


def test_una_tabla_suelta_como_imagen():
    assert chart_forge.table_png(["Mes", "€"], [["Enero", 10], ["Febrero", 12]], D.resolve("ocean_brief")).startswith(b"\x89PNG")


# ── encargo de imagen ──
def test_el_encargo_dice_en_positivo_lo_que_se_quiere_con_paleta_y_tamano():
    b = VisualBriefCompiler(D.resolve("forest_growth")).compile("equipo revisando placas solares sin texto", ratio=16 / 9, space="left")
    p = b["prompt"]
    assert "sin texto" not in p and "unmarked" in p and D.resolve("forest_growth").colors["primary"] in p and "on the left" in p
    assert b["shot"] == "people" and (b["width"], b["height"]) == (1024, 576)
    assert size_for(1) == (1024, 1024) and compile_brief("vista aérea de un puerto")["shot"] == "aerial"
    with pytest.raises(ValueError):
        compile_brief("  sin texto ")


# ── paquete ──
@pytest.mark.parametrize("kind, dentro", [("slides", ("pptx", "pdf", "png")), ("docs", ("docx", "pdf", "md", "png")), ("sheet", ("xlsx", "csv"))])
def test_el_paquete_lleva_todo_y_lo_que_falta_se_dice(tmp_path, kind, dentro, monkeypatch):
    from app.artifacts import export_bundle
    from app.artifacts.samples import catalog as _c  # noqa: F401
    st = ArtifactStore(tmp_path)
    cont = {"slides": {"title": "T", "slides": [{"layout": "title", "title": "Hola"}, {"layout": "bullets", "title": "Dos", "bullets": ["a", "b"]}]},
            "docs": {"title": "T", "blocks": [{"type": "heading", "level": 1, "text": "Uno"}, {"type": "paragraph", "text": "Texto"}]},
            "sheet": {"version": 2, "active": 0, "sheets": [{"name": "H", "columns": 2, "rows": [["a", "b"], ["x", 1]]}]}}[kind]
    a = st.create(kind, "Mi: trabajo", cont)
    data, faltan = export_bundle.build(st, a)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        ns = z.namelist()
        assert not faltan and {n.rsplit(".", 1)[1] for n in ns} == {*dentro, "txt"} and all(".." not in n and ":" not in n for n in ns)
    if kind == "docs":
        real = kinds.get("docs").export
        monkeypatch.setattr(kinds.get("docs"), "export", lambda a, f, d: (_ for _ in ()).throw(ValueError("sin motor")) if f == "pdf" else real(a, f, d))
        data, faltan = export_bundle.build(st, a)
        assert any("sin motor" in f for f in faltan) and b"sin motor" in zipfile.ZipFile(io.BytesIO(data)).read("LEEME.txt")


# ── piezas atadas a su hoja ──
def libro(st, ventas=1500):
    return st.create("sheet", "Ventas", {"version": 2, "active": 0, "sheets": [{"name": "Datos", "columns": 2, "rows": [["Mes", "Ventas"], ["Enero", 1000], ["Febrero", ventas], ["Marzo", "=B2+B3"]]}]})


def test_si_cambia_la_hoja_cambia_el_grafico_y_la_cifra_que_lo_citaba(tmp_path):
    st = ArtifactStore(tmp_path)
    h = libro(st)
    fuente = project_sync.sources(st)[0]
    assert fuente["ref"] == "Datos!A1:B4"
    p = st.create("slides", "P", {"title": "P", "slides": [{"layout": "title", "title": "P"}, {"layout": "chart", "title": "Febrero llega a 1.500", "bullets": ["En 2025 sube"], "chart": {"kind": "bar", "categories": ["x"], "series": [{"name": "y", "values": [1]}]}}]})
    p = project_sync.link(st, p["id"], 1, h["id"], fuente["ref"])
    assert p["content"]["slides"][1]["chart"]["series"][0]["values"] == [1000, 1500, 2500]
    st.patch(h["id"], h["revision"], [{"op": "set", "path": "/sheets/0/rows/2/1", "value": 1800}])
    s = st.get(p["id"])["content"]["slides"][1]
    assert s["chart"]["series"][0]["values"] == [1000, 1800, 2800]                 # también la que sale de una fórmula
    assert s["title"] == "Febrero llega a 1.800" and s["bullets"] == ["En 2025 sube"]
    rev = st.get(p["id"])["revision"]
    st.step(p["id"], "undo")
    assert st.get(p["id"])["content"]["slides"][1]["title"].endswith("1.500") and st.get(p["id"])["revision"] > rev


def test_un_origen_que_desaparece_se_dice_y_no_estropea_nada(tmp_path):
    st = ArtifactStore(tmp_path)
    h = libro(st)
    d = st.create("docs", "D", {"title": "D", "blocks": [{"id": "btabla1", "type": "table", "header": ["a", "b"], "rows": [["1", "2"]]}]})
    project_sync.link(st, d["id"], "btabla1", h["id"], "Datos!A1:B4")
    antes = st.get(d["id"])["content"]
    assert antes["blocks"][0]["rows"][1] == ["Febrero", "1.500"]
    st.trash(h["id"])
    r = project_sync.refresh(st, d["id"])
    assert r["broken"] and not r["changed"] and st.get(d["id"])["content"] == antes
    project_sync.unlink(st, d["id"], "btabla1")
    assert project_sync.links(st, d["id"]) == []


def test_enviar_una_hoja_a_presentacion_la_deja_atada(tmp_path):
    from app.artifacts import env_bridge
    st = ArtifactStore(tmp_path)
    h = libro(st)
    r = env_bridge.send(st, h["id"], "slides")
    assert len(project_sync.links(st, r["id"])) == 1
    st.patch(h["id"], h["revision"], [{"op": "set", "path": "/sheets/0/rows/2/1", "value": 1800}])
    assert "1.800" in str(st.get(r["id"])["content"])


def test_enlaces_no_validos(tmp_path):
    st = ArtifactStore(tmp_path)
    h, d = libro(st), None
    d = st.create("slides", "P", {"title": "P", "slides": [{"layout": "title", "title": "P"}]})
    for args in ((0, h["id"], "Datos!A1:B4"), (9, h["id"], "Datos!A1:B4"), (0, d["id"], "x")):
        with pytest.raises(ValueError):
            project_sync.link(st, d["id"], *args)
