"""E15 · la guía de diseño de cada proyecto (`DESIGN.md`) y los cambios de aspecto hechos a mano, sin modelo."""
from __future__ import annotations

import asyncio
import copy
import io
import sys
from pathlib import Path

import pytest

from app.artifacts import aci, design_guide, page_kind, samples, slide_view
from app.artifacts import design_system as ds
from app.artifacts.store import ArtifactStore
from app.environments import design_system as D
from app.environments import design_system_guard as G
from app.environments import scene, slides_engine
from app.environments.color import contrast, hex6
from app.environments.layers import svg_from_board

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_environments_e2e import entorno  # noqa: E402, F401

OCEANO = G.Guide(D.resolve("ocean_brief"))
MESA = {"artboards": [{"id": "a1", "name": "Post", "kind": "svg", "width": 800, "height": 800, "background": "#fbfcfe", "source": "<svg xmlns='http://www.w3.org/2000/svg'/>", "layers": [
    {"id": "l1", "type": "text", "x": 40, "y": 40, "w": 600, "h": 90, "text": "Hola", "fontSize": 60, "color": "#ff00aa"},
    {"id": "l2", "type": "rect", "x": 0, "y": 700, "w": 800, "h": 100, "fill": "#12406e"}]}]}
PAGINA = {"html": "<style>:root{--primary:#12406e;--background:#fbfcfe;--text:#10243a}.b{background:#6366f1;color:#fff}</style><main><h1 style='color:#ff00aa'>Hola</h1><p>El código #ff00aa no es un estilo.</p><button class='b'>Ir</button></main>"}


# ── DESIGN.md ──
@pytest.mark.parametrize("tema", D.THEME_IDS)
def test_la_guia_de_cada_tema_se_escribe_y_se_vuelve_a_leer_igual(tema):
    st = D.resolve(tema)
    g = G.parse(G.render(st, name="Proyecto", notes="- Nada de sombras."))
    assert g.style.colors == st.colors and g.style.fonts == st.fonts and g.notes == "- Nada de sombras."


def test_una_guia_retocada_a_mano_y_en_otro_idioma_vale():
    g = G.parse("# Style\n\nBase theme: swiss_minimal\n\n* **Primary**: #0a5\n- Heading: Georgia\n- Usa siempre fotos propias: sin bancos de imágenes.\n")
    assert g.style.colors["primary"] == "#00aa55" and g.style.fonts["heading"][0] == "Georgia" and "fotos propias" in g.notes


@pytest.mark.parametrize("mal", ["", "hola", "Tema base: no_existe", "- Principal: `azul`", "- Fondo: #ffffff\n- Texto: #eeeeee", "x" * 30_000])
def test_una_guia_inservible_dice_por_que(mal):
    with pytest.raises(G.GuideError):
        G.parse(mal)


def test_detecta_y_corrige_colores_que_no_estan_en_la_guia():
    r = G.check("design", MESA, OCEANO)
    assert [x["where"] for x in r] == ["/artboards/0/layers/0/color"] and r[0]["found"] == "#ff00aa"
    antes = copy.deepcopy(MESA)
    c, n = G.fix("design", MESA, OCEANO)
    capa = c["artboards"][0]["layers"][0]
    assert n == 1 and MESA == antes and capa["color"] in OCEANO.style.colors.values() and contrast(capa["color"], "#fbfcfe") >= 3
    assert G.check("design", c, OCEANO) == [] and capa["text"] == "Hola"


def test_en_una_pagina_corrige_el_css_y_no_el_texto():
    c, n = G.fix("page", PAGINA, OCEANO)
    assert n >= 2 and "#6366f1" not in c["html"] and "El código #ff00aa no es un estilo." in c["html"] and "color:#ff00aa" not in c["html"]
    assert G.check("page", c, OCEANO) == []
    page_kind.validate_content(c)


def test_las_mezclas_del_tema_cumplen_y_los_colores_de_siempre_de_los_modelos_no():
    for t in D.THEME_IDS:
        st = D.resolve(t)
        assert all(G.allowed(v, st) for v in st.colors.values()) and not G.allowed("#6366f1", st), t
        for lay in ({"layout_id": "hero", "title": "Uno"}, {"layout_id": "bullets", "title": "Dos", "points": ["a", "b"]}):
            assert G.check("design", {"artboards": [scene.compose(lay, st).board]}, G.Guide(st)) == [], t


def test_tres_direcciones_distintas_y_sin_repetir_la_actual():
    d = G.directions("informe de energía", D.resolve("ocean_brief"))
    assert len({s.theme for s in d}) == 3 and "ocean_brief" not in {s.theme for s in d} and d[0].theme == "forest_growth"
    assert len({s.colors["background"] for s in d}) >= 2


# ── guardada por proyecto ──
@pytest.fixture
def almacen(tmp_path, monkeypatch):
    monkeypatch.setattr("app.platform_support.paths.data_dir", lambda **_k: tmp_path)
    return ArtifactStore(tmp_path / "artifacts")


def _presentacion() -> dict:
    return samples.catalog("slides", "es")[1]["content"]


def test_la_guia_es_del_proyecto_y_va_a_la_par_de_sus_tokens(almacen, tmp_path):
    a = almacen.create("slides", "Uno", _presentacion(), actor="user", project_id="prj-aaaaaaaa")
    b = almacen.create("slides", "Dos", _presentacion(), actor="user", project_id="prj-aaaaaaaa")
    suelto = almacen.create("slides", "Tres", _presentacion(), actor="user")
    texto = G.render(D.resolve("forest_growth"), notes="- Sin sombras.")
    assert design_guide.read(almacen, a["id"])["exists"] is False
    design_guide.save(almacen, a["id"], texto)
    assert (tmp_path / "projects/prj-aaaaaaaa/DESIGN.md").is_file()
    assert design_guide.load(almacen, almacen.get(b["id"])).style.theme == "forest_growth" and design_guide.load(almacen, almacen.get(suelto["id"])) is None
    s = ds.DesignSystemStore(tmp_path)
    assert s.get("prj-aaaaaaaa")["tokens"]["--primary"] == D.resolve("forest_growth").colors["primary"]
    s.put("prj-aaaaaaaa", {"tokens": {**s.get("prj-aaaaaaaa")["tokens"], "--primary": "#005500"}})                   # lo que cambian las herramientas llega a la guía
    guia = (tmp_path / "projects/prj-aaaaaaaa/DESIGN.md").read_text(encoding="utf-8")
    assert "#005500" in guia and "Sin sombras" in guia
    art, n = design_guide.fix(almacen, b["id"])
    assert n and art["content"]["theme"]["primary"] == "#005500" and art["revision"] == b["revision"] + 1
    assert design_guide.fix(almacen, b["id"])[1] == 0


def test_lo_que_se_crea_nace_con_la_guia_y_un_retoque_que_pide_color_se_respeta():
    g = G.Guide(D.resolve("forest_growth"))
    c, _ = design_guide.after("design", MESA, g, created=True, ask="un post")
    assert G.check("design", c, g) == [] and "#ff00aa" not in c["artboards"][0]["source"]
    assert design_guide.after("design", MESA, g, created=False, ask="pon el título en rosa")[1] == 0
    assert design_guide.after("design", MESA, OCEANO, created=False, ask="cambia el texto")[1] == 1


def test_el_tema_que_propone_el_modelo_cede_ante_la_guia():
    from app.artifacts.gen.base import Job
    from app.artifacts.gen.deep import theme
    j = Job("slides", "create", "una presentación", {"slides": []})
    j.extra["guide"] = G.Guide(D.resolve("signal_ink"))
    assert theme(j, "ocean_brief")["system"] == "signal_ink"


# ── barra de diseño ──
def _una(look, **k):
    return {"layout": "two_columns", "title": "Hoy y mañana", "left_title": "Hoy", "left": ["Sin control", "Coste fijo"], "right_title": "Mañana", "right": ["Por horas"], **k, "look": look}


def test_el_aspecto_de_un_campo_sale_igual_en_pantalla_y_en_powerpoint():
    from pptx import Presentation
    c = {"title": "T", "lang": "es", "theme": D.to_content(D.resolve("ocean_brief")), "slides": [
        _una({"title": {"color": "accent", "scale": 0.8, "align": "center"}, "left": {"bold": True, "color": "#227733", "font": "mono", "space": 2}, "slide": {"background": "#10243a"}})]}
    from app.artifacts import kinds
    kinds.get("slides").validate(c)
    e = slide_view.one(c, None, 0)
    normal = slide_view.one({**c, "slides": [{k: v for k, v in c["slides"][0].items() if k != "look"}]}, None, 0)
    tit, tit0 = (next(ly for ly in x.board["layers"] if ly["name"] == "titulo") for x in (e, normal))
    st = D.resolve("ocean_brief")
    assert tit["color"] == st.colors["accent"] and tit["align"] == "center" and tit["fontSize"] < tit0["fontSize"]
    assert e.board["background"] == "#10243a" and e.style is not None and normal.style is None
    der = next(ly for ly in e.board["layers"] if ly["name"] == "derecha")
    assert contrast(der["color"], e.style.colors["surface"]) >= 4.5                              # lo que no se ha tocado se sigue leyendo
    prs = Presentation(io.BytesIO(slides_engine.to_pptx(slide_view.items(c), slide_view.style(c), title="T")))
    lista = [s for s in prs.slides[0].shapes if s.name == "Lista"][0].text_frame.paragraphs[0]
    assert lista.font.bold and str(lista.font.color.rgb) == "227733" and "Courier" in lista.font.name
    assert svg_from_board(e.board).count("#227733") >= 1


@pytest.mark.parametrize("mal", [{"title": {"color": "red;x"}}, {"title": {"scale": 9}}, {"otro": {}}, {"title": {"margin": 1}}])
def test_un_aspecto_raro_no_se_guarda(mal):
    from app.artifacts import kinds
    with pytest.raises(ValueError):
        kinds.get("slides").validate({"title": "T", "slides": [_una(mal)]})


def test_cambiar_de_tema_conserva_el_aspecto_y_el_color_por_papel_sigue_al_tema():
    c = {"title": "T", "lang": "es", "theme": D.to_content(D.resolve("ocean_brief")), "slides": [_una({"title": {"color": "accent"}})]}
    n = aci.restyle_content("slides", {"type": "slides", "content": c}, D.resolve("forest_growth"))
    tit = next(ly for ly in slide_view.one(n, None, 0).board["layers"] if ly["name"] == "titulo")
    assert tit["color"] == D.resolve("forest_growth").colors["accent"]


def test_una_pagina_se_edita_por_elementos_y_lo_demas_no_cambia():
    doc = page_kind.build_document(PAGINA, "abc", edit=True)
    assert 'data-ax-n="0"' in doc and "page-design" in doc and "data-ax-n" not in page_kind.build_document(PAGINA, "abc")
    import re
    n = int(re.search(r'<h1[^>]*data-ax-n="(\d+)"', doc)[1])
    html = page_kind.edit(PAGINA["html"], [{"n": n, "text": "<b>Adiós</b>", "style": {"color": "var(--primary)", "font-size": "40px"}}])
    assert "&lt;b&gt;Adiós" in html and "color: var(--primary); font-size: 40px" in html and "data-ax" not in html and "El código #ff00aa" in html
    page_kind.validate_content({"html": html})
    for mal in ([{"n": 99, "text": "x"}], [{"n": n, "style": {"position": "fixed"}}], [{"n": n, "style": {"color": "url(x)"}}], [{"n": n, "style": {"font-family": "x;color:red"}}], [{"n": 0, "text": "x"}], [], "x"):
        with pytest.raises(page_kind.PageError):
            page_kind.edit(PAGINA["html"], mal)


def test_por_la_api_y_sin_llamar_a_ningun_modelo(entorno, monkeypatch):  # noqa: F811
    async def prohibido(*_a, **_k):
        raise AssertionError("la barra de diseño no usa el modelo")
    monkeypatch.setattr("app.artifacts.env_llm.run", prohibido)
    _m, abrir = entorno
    with abrir() as c:
        def ok(r):
            assert r.status_code == 200, r.text
            return r.json()
        a = ok(c.post("/api/art", json={"type": "slides", "title": "Plan de energía", "content": _presentacion()}))
        base = f"/api/studio/{a['id']}"
        d = {**a["content"]["slides"][0], "title": "Sin guardar", "look": {"title": {"color": "accent"}}}
        r = ok(c.post(base + "/slide", json={"n": 0, "slide": d}))
        assert "guardar" in r["svg"] and next(z for z in r["fields"] if z["field"] == "title")["color"]
        assert ok(c.get(f"/api/art/{a['id']}"))["revision"] == a["revision"]
        dirs = ok(c.post(base + "/directions", json={}))["directions"]
        assert len(dirs) == 3 and all(x["preview"].startswith("<svg") for x in dirs)
        g = ok(c.get(base + "/guide"))
        assert not g["exists"] and hex6(g["colors"]["primary"])
        assert c.put(base + "/guide", json={"text": "nada"}).status_code == 400
        nueva = ok(c.put(base + "/guide", json={"text": G.render(D.resolve("signal_ink"))}))
        assert nueva["exists"] and nueva["off"] > 0
        assert ok(c.post(base + "/guide/fix", json={}))["fixed"] == nueva["off"]
        assert ok(c.get(base + "/guide"))["off"] == 0
        assert not ok(c.delete(base + "/guide"))["exists"]
        assert c.put(base + "/guide", json={"text": nueva["text"], "incognito": True}).status_code == 403
        p = ok(c.post("/api/art", json={"type": "page", "title": "P", "content": PAGINA}))
        assert "data-ax-n" in c.get(f"/api/art2/{p['id']}/page?edit=true").text
        cuerpo = {"base_revision": p["revision"], "edits": [{"n": 2, "text": "Nuevo"}]}
        assert "Nuevo" in ok(c.post(f"/api/studio/{p['id']}/design", json=cuerpo))["content"]["html"]
        assert c.post(f"/api/studio/{p['id']}/design", json=cuerpo).status_code == 409


def test_generar_con_guia_avisa_de_lo_que_ha_corregido(almacen):
    """De punta a punta con un modelo simulado que se salta la guía."""
    from app.artifacts.gen import service
    a = almacen.create("page", "Web", {"html": ""}, actor="user", project_id="prj-bbbbbbbb")
    design_guide.save(almacen, a["id"], G.render(D.resolve("ocean_brief")))

    async def run(_msgs, _tokens, fmt=None, temperature=0.3, on_delta=None, **_k):
        return {"text": "```html\n<style>.b{background:#6366f1;color:#ffffff}</style><main><h1>Hola a todos</h1><p>Una página de prueba con texto suficiente.</p><button class='b'>Ir</button></main>\n```", "done_reason": "stop"}

    async def todo():
        art = almacen.get(a["id"])
        return [e async for e in service.stream(almacen, art, service.parse_body(art, {"ask": "crea una página"}), run, 20_000, str)]
    ev = asyncio.run(todo())[-1]
    assert ev["type"] == "done", ev
    assert any(n["code"] == "design_fixed" for n in ev["notes"]) and "#6366f1" not in almacen.get(a["id"])["content"]["html"]
