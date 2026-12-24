"""1.2 en Chromium: la barra de diseño, las direcciones y la guía. Ninguna de estas acciones llama al modelo."""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent / "e2e"))

from app.environments import design_system as D  # noqa: E402

FOTOS = os.environ.get("ANDROMEDA_E2E_FOTOS")
DECK = {"title": "Solar", "lang": "es", "theme": D.to_content(D.resolve("ocean_brief")), "slides": [
    {"layout": "title", "title": "Energía solar", "subtitle": "Propuesta para la nave"},
    {"layout": "bullets", "title": "Tres razones", "bullets": ["Se paga sola en seis años", "Baja la factura un 40 %", "Hay ayudas hasta junio"]}]}
MESA = {"artboards": [{"id": "a1", "name": "Post", "kind": "svg", "width": 800, "height": 800, "background": "#fbfcfe", "source": "<svg xmlns='http://www.w3.org/2000/svg'/>", "layers": [
    {"id": "l1", "type": "text", "x": 60, "y": 80, "w": 600, "h": 90, "text": "Hola", "fontSize": 60, "color": "#ff00aa"},
    {"id": "l2", "type": "rect", "x": 0, "y": 700, "w": 800, "h": 100, "fill": "#12406e"}]}]}
PAGINA = {"html": "<style>:root{--primary:#12406e;--background:#fbfcfe;--text:#10243a}main{padding:40px}.b{background:var(--primary);color:#fff}</style><main><h1>Hola a todos</h1><p class='t'>Primero</p><p class='t'>Segundo</p><button class='b'>Ir</button></main>"}


def _foto(p, nombre):
    if FOTOS:
        p.screenshot(path=f"{FOTOS}/{nombre}.png")


@pytest.fixture
def app(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright
    with stack(tmp_path) as (port, _), sync_playwright() as pw:
        b = pw.chromium.launch()
        p = b.new_page(viewport={"width": 1366, "height": 860}, locale="es-ES", device_scale_factor=1)
        p.set_default_timeout(12000)
        p.errores, p.modelo = [], []
        p.on("pageerror", lambda e: p.errores.append(str(e)))
        p.on("request", lambda r: p.modelo.append(r.url) if r.url.endswith(("/generate", "/complete", "/api/chat")) else None)
        p.goto(f"http://127.0.0.1:{port}/")
        p.locator("textarea[data-composer]").wait_for()
        p.evaluate("window.dispatchEvent(new CustomEvent('andromeda:go-tab',{detail:'artifacts'}))")
        p.get_by_test_id("create-docs").click()                                        # monta el estudio
        p.locator('.ax-shell[data-type="docs"]').wait_for()
        yield p
        assert p.errores == [] and p.modelo == []
        b.close()


def _api(p, path, body=None):
    return p.evaluate("""async ([path, body]) => { const r = await fetch(path, body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {}); return r.json() }""", [path, body])


def _abre(p, tipo, contenido, titulo="Prueba"):
    a = _api(p, "/api/art", {"type": tipo, "title": titulo, "content": contenido})
    assert a.get("id"), json.dumps(a)[:400]
    p.evaluate("id => window.dispatchEvent(new CustomEvent('andromeda:art-open',{detail:{id}}))", a["id"])
    p.locator(f'.ax-shell[data-type="{tipo}"]').wait_for()
    return a["id"]


def _contenido(p, aid):
    return _api(p, f"/api/art/{aid}")["content"]


def _barra(p):
    p.locator("[data-tool=design]").click()
    b = p.get_by_test_id("design-bar")
    b.wait_for()
    return b


def _color(p, barra, etiqueta, n):
    barra.get_by_role("button", name=etiqueta, exact=True).click()
    p.locator(".dm-colors .dz-sw").nth(n).click()


@pytest.mark.e2e
def test_barra_en_diapositivas(app):
    from playwright.sync_api import expect
    p = app
    aid = _abre(p, "slides", DECK)
    b = _barra(p)
    p.locator('.sl-zone[data-field="title"]').click()
    _color(p, b, "Color", 1)
    b.get_by_role("button", name="Más grande").click()
    b.get_by_role("button", name="Todos los iguales").click()
    b.get_by_role("button", name="Centrar").click()
    caja = b.get_by_label("Texto")
    caja.fill("Energía solar para todos")
    caja.press("Enter")
    expect(p.locator('img[src^="data:image/svg"]').first).to_be_visible()
    p.wait_for_timeout(400)
    _foto(p, "barra-slides")
    assert "look" not in _contenido(p, aid)["slides"][0]                               # nada se guarda hasta pulsar Guardar
    p.get_by_test_id("design-save").click()
    expect(b.get_by_role("button", name="Cerrar")).to_be_visible()
    s = _contenido(p, aid)["slides"]
    assert s[0]["title"] == "Energía solar para todos" and s[0]["look"]["title"]["scale"] == 1.1 and s[0]["look"]["title"]["color"]
    assert s[1]["look"]["title"] == {"align": "center"} and s[1]["title"] == "Tres razones"


@pytest.mark.e2e
def test_barra_en_un_diseno(app):
    from playwright.sync_api import expect
    p = app
    aid = _abre(p, "design", MESA)
    b = _barra(p)
    p.locator(".ax-canvas").get_by_text("Hola", exact=True).first.click(force=True)
    b.get_by_role("button", name="Más grande").click()
    _color(p, b, "Color", 0)
    p.wait_for_timeout(300)
    _foto(p, "barra-diseno")
    b.get_by_role("button", name="Quitar el último cambio").click()
    p.get_by_test_id("design-save").click()
    expect(b.get_by_role("button", name="Cerrar")).to_be_visible()
    capa = _contenido(p, aid)["artboards"][0]["layers"][0]
    assert capa["fontSize"] == 66 and capa["color"] == "#ff00aa"                       # el color se quitó antes de guardar


@pytest.mark.e2e
def test_barra_en_una_pagina(app):
    from playwright.sync_api import expect
    p = app
    aid = _abre(p, "page", PAGINA)
    b = _barra(p)
    f = p.frame_locator('.page-preview iframe[src*="edit=true"]').first
    f.locator("[data-ax-n]").first.wait_for()
    f.get_by_text("Primero").click()                                                   # a escala 1: con escala emulada los clics no llegan a un iframe aislado
    b.get_by_role("button", name="Todos los iguales").click()
    b.get_by_role("button", name="Negrita").click()
    expect(f.get_by_text("Segundo")).to_have_css("font-weight", "700")
    b.get_by_role("button", name="Quitar el último cambio").click()
    expect(f.get_by_text("Segundo")).to_have_css("font-weight", "400")
    b.get_by_role("button", name="Negrita").click()
    expect(f.get_by_text("Segundo")).to_have_css("font-weight", "700")
    _foto(p, "barra-pagina")
    p.get_by_test_id("design-save").click()
    expect(b.get_by_role("button", name="Cerrar")).to_be_visible()
    html = _contenido(p, aid)["html"]
    assert html.count("font-weight: 700") == 2 and "data-ax" not in html
    expect(p.locator(".ax-toast")).to_have_count(0)


@pytest.mark.e2e
def test_direcciones_y_guia(app):
    from playwright.sync_api import expect
    p = app
    aid = _abre(p, "slides", DECK)
    p.locator("[data-tool=style]").click()
    p.get_by_test_id("style-directions").click()
    expect(p.locator(".st-dir")).to_have_count(3)
    p.wait_for_timeout(300)
    _foto(p, "direcciones")
    tema = p.locator(".st-dir").first.get_attribute("data-direction")
    p.locator(".st-dir").first.click()
    p.wait_for_function("async ([id, t]) => (await (await fetch('/api/art/' + id)).json()).content.theme.system === t", arg=[aid, tema])
    g = p.get_by_test_id("style-guide")
    g.locator("summary").click()
    expect(g.locator("textarea")).to_have_value(re.compile("#"))
    g.get_by_role("button", name="Guardar guía").click()
    expect(g.get_by_text("Todo sigue la guía.")).to_be_visible()
    _foto(p, "guia")


@pytest.fixture
def con_modelo(tmp_path, monkeypatch):
    """La app con un modelo que contesta lo que se le deja en la cola."""
    from fake_compat import motor
    from harness import stack
    from playwright.sync_api import sync_playwright
    with motor() as m:
        m.respuestas = []
        m.plan = lambda _c: {"content": json.dumps(m.respuestas.pop(0) if len(m.respuestas) > 1 else m.respuestas[0], ensure_ascii=False)}
        monkeypatch.setenv("ANDROMEDA_PROVIDERS_CONFIG", str(m.config(tmp_path / "providers.yaml")))
        monkeypatch.setenv("ANDROMEDA_OLLAMA_BASE_URL", "http://127.0.0.1:9")
        with stack(tmp_path) as (port, _), sync_playwright() as pw:
            b = pw.chromium.launch()
            p = b.new_page(viewport={"width": 1366, "height": 860}, locale="es-ES")
            p.set_default_timeout(12000)
            errores = []
            p.on("pageerror", lambda e: errores.append(str(e)))
            p.goto(f"http://127.0.0.1:{port}/")
            p.locator("textarea[data-composer]").wait_for()
            p.evaluate("window.dispatchEvent(new CustomEvent('andromeda:go-tab',{detail:'artifacts'}))")
            p.get_by_test_id("create-slides").click()
            p.locator('.ax-shell[data-type="slides"]').wait_for()
            yield p, m
            assert errores == []
            b.close()


@pytest.mark.e2e
def test_crear_piezas_que_funcionan(con_modelo):
    import test_e11_panel as E
    from playwright.sync_api import expect
    p, m = con_modelo
    doc = {"title": "Placas", "lang": "es", "blocks": [{"id": "bplacas1", "type": "paragraph", "text": E.TEXTO}]}
    m.respuestas = [{"title": "Placas en la nave", "turns": E.TURNOS}]
    _abre(p, "docs", doc)
    p.locator("[data-tool=create]").click()
    p.get_by_test_id("panel-audio").click()
    expect(p.get_by_test_id("briefing")).to_contain_text("Placas en la nave", timeout=20000)
    p.get_by_test_id("briefing").locator("summary").click()
    expect(p.locator(".pn-turns li")).to_have_count(4)
    _foto(p, "crear")
    for pieza, resp in (("calculator", E.CALC), ("quiz", E.QUIZ), ("flashcards", E.CARDS), ("dashboard", E.DASH)):
        m.respuestas = [resp]
        p.get_by_test_id(f"panel-{pieza}").click()
        p.locator('.ax-shell[data-type="page"]').wait_for(timeout=20000)
        f = p.frame_locator(".page-preview iframe")
        f.locator("#pz > *, figure svg").first.wait_for()
        p.wait_for_timeout(400)                                                        # el primer clic sintético se pierde si el iframe aislado aún no se ha pintado
        if pieza == "calculator":
            expect(f.locator("output")).to_have_text(re.compile(r"19\.762 €"))
            f.locator("#c-pct").fill("50")
            expect(f.locator("output")).to_have_text(re.compile(r"24\.100 €"))
        elif pieza == "quiz":
            for _ in range(2):
                f.locator(".o button").first.click()
                f.get_by_role("button", name="Siguiente").click()
            expect(f.locator(".n")).to_have_text("2 de 2")
        elif pieza == "flashcards":
            f.locator(".k").click()
            expect(f.locator(".k p")).to_have_text("320")
            f.get_by_role("button", name="La sabía").click()
            expect(f.locator(".a small")).to_have_text("Quedan: 1")
        else:
            expect(f.locator("figure svg rect").nth(2)).to_be_visible()
        p.wait_for_timeout(300)
        _foto(p, f"pieza-{pieza}")
        _abre(p, "docs", doc)
        p.locator("[data-tool=create]").click()
