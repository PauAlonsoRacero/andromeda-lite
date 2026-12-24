"""StudioCraft P5: PowerPoint nativo ligado al tema, edición de una sola diapositiva y modo técnico."""
import copy
import io
import re
import zipfile

import pytest

from app.artifacts import aci, export_fidelity
from app.artifacts import assemble as A
from app.artifacts.store import ArtifactStore
from app.environments import blueprint as B
from app.environments import design_system as D
from app.environments import slides_engine as S
from app.environments import slides_touying as T
from tests.test_studio_p2_aci import SECS


@pytest.fixture
def store(tmp_path):
    return ArtifactStore(tmp_path)


def crea(store, tid="editorial_paper", **extra):
    bp = B.Blueprint.model_validate({"title": "Plan 2027", "env_type": "slides", "lang": "es", "sections": SECS})
    c = {**A.build(bp, D.resolve(tid)), **extra}
    c["slides"][1]["notes"] = "Recordar el dato"
    return store.create("slides", "Plan 2027", c)


def exporta(store, art, fmt):
    data, _, _ = store.export(art["id"], fmt)
    return data, export_fidelity.take_report()


@pytest.mark.parametrize("tid", D.THEME_IDS)
def test_pptx_valido_nativo_y_con_su_tema(store, tid):
    from pptx import Presentation
    data, _ = exporta(store, crea(store, tid), "pptx")
    assert S.problems(data) == []
    prs = Presentation(io.BytesIO(data))
    assert len(prs.slides) == len(SECS)
    formas = [sh for sl in prs.slides for sh in sl.shapes]
    assert any(sh.has_chart for sh in formas) and any(sh.has_table for sh in formas)
    assert prs.slides[0].shapes.title.text_frame.text == "Plan 2027"
    assert prs.slides[1].notes_slide.notes_text_frame.text == "Recordar el dato"
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        tema = z.read("ppt/theme/theme1.xml").decode()
        xml = "".join(z.read(n).decode() for n in z.namelist() if n.startswith("ppt/slides/slide") or n.startswith("ppt/charts/chart"))
    st = D.resolve(tid)
    assert st.colors["primary"][1:].upper() in tema and D.office_font(st, "heading") in tema
    assert 'schemeClr val="accent1"' in xml and '"+mj-lt"' in xml and "buChar" in xml
    assert st.colors["primary"][1:].upper() not in xml                             # el color sale del tema, no está escrito en cada forma


def test_iconos_y_formas_del_lienzo_van_ligados_al_tema():
    st = D.resolve()
    d = S._Pptx(st, "x")
    sl = d.prs.slides.add_slide(d.prs.slide_layouts[6])
    from app.environments.layers import primitives
    for p in primitives([{"id": "i", "type": "icon", "icon": "check", "x": 10, "y": 10, "w": 60, "h": 60, "stroke": st.colors["primary"], "strokeWidth": 4}]):
        d.layer(sl, p, "body")
    from lxml import etree
    x = b"".join(etree.tostring(sh._element) for sh in sl.shapes)
    assert b"custGeom" in x and b'schemeClr val="accent1"' in x


@pytest.mark.parametrize("fmt", ["pdf", "html"])
def test_pdf_y_html_con_tema(store, fmt):
    data, rep = exporta(store, crea(store), fmt)
    assert rep["verified"]
    if fmt == "html":
        assert data.count(b"<svg") == len(SECS) and b"<script" not in data
    else:
        from pypdf import PdfReader
        r = PdfReader(io.BytesIO(data))
        assert len(r.pages) == len(SECS) and len(r.outline) == len(SECS)


def test_editar_una_diapositiva_deja_las_demas_iguales_tambien_en_el_archivo(store):
    art = crea(store)
    antes = S.slide_parts(exporta(store, art, "pptx")[0])
    k = next(i for i, s in enumerate(art["content"]["slides"]) if s["layout"] == "timeline")
    sid = art["content"]["slides"][k]["id"]
    aci.patch_section(store, art["id"], sid, {"steps": [{"when": "Mayo", "title": "Otra cosa"}]}, base_revision=art["revision"])
    despues = S.slide_parts(exporta(store, store.get(art["id"]), "pptx")[0])
    limpio = lambda b: re.sub(rb"\d{4}-\d\d-\d\dT[\d:]+Z", b"", b)
    assert [n for n in antes if limpio(antes[n]) != limpio(despues[n])] == [k + 1]


def test_presentaciones_de_siempre_siguen_su_camino(store):
    a = store.create("slides", "X", {"title": "X", "slides": [{"layout": "bullets", "title": "Hola", "bullets": ["uno"]}]})
    data, _ = exporta(store, a, "pptx")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert b"+mj-lt" not in z.read("ppt/slides/slide1.xml")


def test_un_archivo_roto_se_detecta(store):
    data, _ = exporta(store, crea(store), "pptx")
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as a, zipfile.ZipFile(out, "w") as b:
        for i in a.infolist():
            if "embeddings" not in i.filename:
                b.writestr(i, a.read(i))
    assert any("falta" in p for p in S.problems(out.getvalue()))


# ── modo técnico ──
ITEMS = [{"section": s, "notes": "Nota del orador"} for s in SECS] + [{"section": {"layout_id": "bullets", "title": "Energía", "points": ["Masa y energía: $E = m c^2$", "Cuesta $5 y luego $10", "Raro: $#read(\"x\")$"]}, "notes": ""}]


def test_fuente_touying_lleva_pasos_ecuaciones_diagrama_y_notas():
    src = T.to_source(ITEMS, D.resolve("tech_slate"), title="Demo")
    for x in ("#pause", "#meanwhile", "#speaker-note[", "diagram(", "cetz.canvas", "$E = m c^2$", "@preview/touying"):
        assert x in src
    assert '#text("Raro: $#read(' in src and '"Cuesta $5 y luego $10"' in src


def test_modo_tecnico_sin_complementos_sale_normal_y_avisa(store, monkeypatch):
    monkeypatch.setattr(T, "available", lambda: False)
    data, rep = exporta(store, crea(store, mode="technical"), "pdf")
    assert data[:5] == b"%PDF-" and any("Touying" in w for w in rep["warnings"])


def test_el_contenido_no_cambia_al_exportar(store):
    art = crea(store)
    c = copy.deepcopy(art["content"])
    exporta(store, art, "pptx")
    assert store.get(art["id"])["content"] == c


def test_los_paquetes_de_touying_son_los_que_pide_la_fuente():
    """La fuente y el complemento van a la vez: si cambia una versión, el PDF técnico dejaría de compilar. `fletcher.hide` ya no existe en la 0.6."""
    from app.environments import packs
    hay = {f"{n}:{v}" for n, v, _, _ in packs._TYPST_PKGS}
    assert {T.TOUYING, T.CETZ, T.FLETCHER} <= hay and all(f.into == "preview/" + f.name.removesuffix(".tar.gz").rpartition("-")[0] + "/" + f.name.removesuffix(".tar.gz").rpartition("-")[2] for f in packs.TYPST_PACKAGES.files())
    assert "touying-reduce.with(fletcher)" in T._HEAD and "fletcher.hide" not in T._HEAD
