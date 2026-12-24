"""Diseño unificado de la 1.2: conectores plegables sin salto, CLI como MCP, un solo estilo de caja, página de proyecto,
biblioteca de prompts y tareas programadas fuera de Configuración. Uso: python diseno_flow.py <puerto> [capturas]"""
import json
import pathlib
import sys

from playwright.sync_api import expect, sync_playwright

PORT = sys.argv[1]
OUT = pathlib.Path(sys.argv[2]) if len(sys.argv) > 2 else None
PROYECTO = [{"id": "p1", "name": "Trabajos Master", "description": "Con buena calidad", "instructions": "", "mode": "chat", "memory": "",
             "conversationIds": [], "schedule": {"enabled": False}, "createdAt": "2026-12-01T10:00:00Z"}]

# Pulsa una ficha, para la animación de altura a la mitad y devuelve cómo está antes, en medio y al final.
MIDE = """async (i) => {
  const c = document.querySelector('.cfg-content'), tile = document.querySelectorAll('.mcp-tile')[i], b = tile.querySelector('button')
  const foto = () => ({ scroll: c.scrollTop, alto: tile.offsetHeight, top: b.getBoundingClientRect().top, vivo: tile.isConnected })
  const antes = foto()
  b.click()
  const anim = (tile.querySelector('.mcp-tile-fold')?.getAnimations() || []).find(a => a.transitionProperty === 'grid-template-rows')
  let medio = null
  if (anim) { anim.pause(); anim.currentTime = 40; medio = foto(); anim.play() }
  await new Promise(ok => setTimeout(ok, 900))
  return { antes, medio, fin: foto() }
}"""
CAJAS = """(sel) => [...document.querySelectorAll(sel)].filter(e => e.offsetParent && !e.parentElement.closest(sel)).map(e => {
  const s = getComputedStyle(e); return [s.backgroundColor, s.backgroundImage, s.borderTopColor, s.borderTopLeftRadius, s.boxShadow].join(' | ') })"""
CAJA = (".card, .sheet-card, .kpi-card, .settings-fold, .mcp-tile, .cli-try-box, .u4-scout, .pj-card, .an-card, .mx-card, .ch-card, "
        ".cust-card, .cat-tile, .ios-model-card, .emb-status, .vs-voice")


def ficha(pg, i):
    """La ficha crece y mengua en altura, su cabecera no se mueve y la página no vuelve al principio."""
    abre = pg.evaluate(MIDE, i)
    a, m, f = abre["antes"], abre["medio"], abre["fin"]
    assert f["vivo"], "la lista de conectores se volvió a montar"
    assert a["scroll"] > 0 and f["scroll"] > 0, "la página saltó al principio"
    assert abs(f["top"] - a["top"]) <= 2, "la cabecera pulsada se movió"
    assert m and a["alto"] < m["alto"] < f["alto"], ("se abre de golpe", abre)
    cierra = pg.evaluate(MIDE, i)
    c, m, g = cierra["antes"], cierra["medio"], cierra["fin"]
    assert m and g["alto"] < m["alto"] < c["alto"], ("se cierra de golpe", cierra)
    assert g["alto"] <= a["alto"] + 2 and g["scroll"] > 0


with sync_playwright() as p:
    b = p.chromium.launch()
    cx = b.new_context(viewport={"width": 1400, "height": 760}, locale="es-ES")
    cx.add_init_script("if(!localStorage.getItem('seed')){localStorage.setItem('seed','1');localStorage.setItem('andromeda_lang','es');"
                       f"localStorage.setItem('andromeda_projects',{json.dumps(json.dumps(PROYECTO))})}}")
    pg = cx.new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.set_default_timeout(8000)
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)
    cajas = {}

    def anota(k):
        pg.wait_for_timeout(700)
        if OUT:
            pg.screenshot(path=str(OUT / f"diseno-{k}.png"))
        for c in pg.evaluate(CAJAS, CAJA):
            cajas.setdefault(c, set()).add(k)

    def ir(nombre):
        pg.locator(".sidebar, nav, aside").get_by_role("button", name=nombre, exact=True).first.click()

    # ── Conectores ──
    pg.keyboard.press("ControlOrMeta+,")
    expect(pg.locator(".cfg-nav [data-section=privacy]")).to_be_visible()
    expect(pg.locator(".cfg-nav [data-section=schedules]")).to_have_count(0)
    pg.locator(".cfg-nav [data-section=mcp]").click()
    pg.locator(".mcp-tile").nth(8).wait_for()
    anota("mcp")
    pg.locator(".cfg-content").evaluate("e => e.scrollTop = 220")
    ficha(pg, 7)
    pg.locator(".cfg-content").evaluate("e => e.scrollTop = 0")
    pg.get_by_role("tab", name="CLI").click()
    pg.locator("[data-connector=git]").wait_for()
    expect(pg.locator(".cli-panel .panel-page-title")).to_be_visible()
    expect(pg.locator(".cli-panel .kpi-card")).to_have_count(3)
    anota("cli")
    pg.locator("[data-connector=git] > button").click()
    expect(pg.locator("[data-connector=git] .mcp-tile-body")).to_be_visible()

    # ── El resto de Configuración ──
    for s in ("general", "voice", "models", "memory", "storage", "privacy"):
        pg.locator(f".cfg-nav [data-section={s}]").click()
        anota(s)
    pg.get_by_role("tab", name="Seguridad").click()
    anota("seguridad")

    # ── Prompts: buscar, categorías y propios; pulsar uno lo lleva al chat ──
    pg.locator(".cfg-nav [data-section=prompts]").click()
    caja = pg.locator(".plib")
    caja.get_by_role("searchbox").fill("tests")
    expect(caja.locator(".plib-name", has_text="Escribir tests")).to_be_visible()
    caja.get_by_role("searchbox").fill("")
    caja.get_by_role("tab", name="Mis prompts").click()
    caja.get_by_role("button", name="Nuevo prompt").click()
    caja.get_by_label("Título (opcional)").fill("Mi saludo")
    caja.get_by_label("Escribe el prompt aquí...").fill("Hola, soy [nombre].")
    caja.get_by_role("button", name="Guardar", exact=True).click()
    caja.locator(".plib-use", has_text="Mi saludo").first.click()
    expect(pg.locator("textarea[data-composer]")).to_have_value("Hola, soy [nombre].")
    expect(pg.locator(".cfg-overlay")).to_have_count(0)

    # ── Páginas ──
    for tab, espera in (("Biblioteca", ".art-create-ic"), ("Analíticas", ".an-card"), ("Diagnóstico", ".st-card"), ("Mods", ".cust-card"), ("Proyectos", ".pj-card")):
        if tab == "Diagnóstico":                      # no está en el menú lateral: se abre desde Ajustes → General
            pg.keyboard.press("ControlOrMeta+,")
            pg.locator(".cfg-nav [data-section=general]").click()
            pg.locator("[data-open-diagnostics]").click()
        else:
            ir(tab)
        pg.locator(espera).first.wait_for()
        anota(tab)
    assert len(cajas) == 1, "hay más de un estilo de caja:\n" + "\n".join(f"{k}  ← {sorted(v)}" for k, v in cajas.items())

    # ── Página de proyecto ──
    pg.locator(".pj-card").click()
    expect(pg.locator(".pj-title")).to_have_text("Trabajos Master")
    expect(pg.locator(".pj-side .pj-row-h .pj-lbl")).to_have_text(["Instrucciones", "Contexto", "Memoria", "Programado"])
    pagina = pg.locator(".pj-page").inner_text()
    assert "onvenci" not in pagina and "Perfiles de agente" not in pagina, pagina
    pg.locator(".pj-desc").click()
    pg.locator("textarea.pj-desc").fill("Descripción nueva")
    pg.keyboard.press("Enter")
    expect(pg.locator("button.pj-desc")).to_have_text("Descripción nueva")
    pg.locator(".pj-menu").click()
    pg.get_by_role("menuitem", name="Renombrar").click()
    pg.locator("input.pj-title").fill("Trabajos del máster")
    pg.keyboard.press("Enter")
    expect(pg.locator("h1.pj-title")).to_have_text("Trabajos del máster")
    pg.locator(".pj-menu").click()
    pg.get_by_test_id("pj-coord").click()
    pg.get_by_test_id("coordinator-board").wait_for()
    pg.set_viewport_size({"width": 760, "height": 900})
    pg.wait_for_timeout(400)
    assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    caja_y = lambda s: pg.locator(s).bounding_box()["y"]
    assert caja_y(".pj-compose") < caja_y(".pj-side") < caja_y(".pj-history")
    assert not errs, errs
    b.close()
