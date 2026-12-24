"""Comprobaciones de accesibilidad (axe-core) en las pantallas nuevas. Uso: python axe_flow.py <puerto> <ruta_axe.min.js> [--informe]
Falla con violaciones «serious» o «critical» (salvo las ya conocidas y listadas en CONOCIDAS, que se declaran, no se ocultan)."""
import json
import pathlib
import sys

from playwright.sync_api import expect, sync_playwright

PORT, AXE = sys.argv[1], pathlib.Path(sys.argv[2])
INFORME = "--informe" in sys.argv
CONOCIDAS: set[str] = set()


def revisar(pg, nombre, selector=None):
    # Entradas animadas (opacidad/desenfoque) falsean el contraste a medias: se mide el estado final, como lo ve el usuario
    pg.wait_for_function("() => document.getAnimations().every(a => a.effect?.getComputedTiming().iterations === Infinity || a.playState !== 'running')", timeout=8000)
    pg.add_script_tag(path=str(AXE))
    res = pg.evaluate("""async (sel) => { const r = await axe.run(sel ? document.querySelector(sel) : document, {resultTypes: ['violations']});
      return r.violations.map(v => ({id: v.id, impact: v.impact, n: v.nodes.length, help: v.help, ej: v.nodes.slice(0,12).map(n => n.target.join(' ') + (n.any[0] && n.any[0].data && n.any[0].data.fgColor ? ' ' + n.any[0].data.fgColor + '/' + n.any[0].data.bgColor + ' ' + n.any[0].data.contrastRatio : ''))})) }""", selector)
    graves = [v for v in res if v["impact"] in ("serious", "critical") and v["id"] not in CONOCIDAS]
    print(f"[{nombre}] violaciones: {len(res)} (graves: {len(graves)})")
    if INFORME or graves:
        for v in res:
            print("   ", v["impact"], v["id"], v["n"], "-", v["help"], v["ej"])
    return graves


with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_context(viewport={"width": 1400, "height": 860}, bypass_csp=True).new_page()   # la CSP de la app bloquea inyectar axe; solo en la prueba
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)      # el arranque deja hecho el onboarding (harness.stack)
    malas = []
    malas += revisar(pg, "chat")
    pg.keyboard.press("ControlOrMeta+k")
    expect(pg.get_by_role("dialog").get_by_role("combobox")).to_be_focused()
    malas += revisar(pg, "paleta", ".pal")
    pg.keyboard.press("Escape")
    expect(pg.get_by_role("dialog")).to_have_count(0)
    pg.get_by_role("button", name="Settings").first.click()
    pg.wait_for_timeout(600)
    for nombre in ("Storage", "Privacy and security"):
        pg.get_by_role("button", name=nombre, exact=True).click()
        pg.wait_for_timeout(900)
        malas += revisar(pg, "ajustes-" + nombre.lower())
    # UI-03: misma sección, vista Seguridad (reglas, dominios, confianza, aprobaciones, aislamiento y red)
    pg.get_by_role("tab", name="Security", exact=True).click()
    pg.wait_for_selector(".sec-view .pv-table", timeout=10000)
    malas += revisar(pg, "ajustes-seguridad")
    assert pg.locator(".sec-view select").count() == 0, "la vista Seguridad no debe usar selects nativos"
    # un cambio persistente pide confirmar: elegir otro valor muestra la confirmación y «Ahora no» no guarda nada
    pg.locator(".sec-view .sec-set").get_by_role("combobox").first.click()
    pg.wait_for_timeout(300)
    opciones = pg.locator("[role=option]")
    assert opciones.count() > 1, "el desplegable de aprobaciones debería ofrecer varias opciones"
    opciones.nth(1).click() if opciones.nth(0).get_attribute("aria-selected") == "true" else opciones.nth(0).click()
    expect(pg.locator(".sec-confirm[role=alertdialog]")).to_be_visible()
    malas += revisar(pg, "ajustes-seguridad-confirmar")
    pg.get_by_role("button", name="Not now").first.click()
    expect(pg.locator(".sec-confirm")).to_have_count(0)
    print("confirmación de cambio persistente: ok")
    pg.get_by_role("tab", name="Privacy", exact=True).click()
    # VIS-09: cada diseño (1.0, 1.1, 1.2) en oscuro y claro, pantalla de chat y Apariencia
    for d in ("1.0", "1.1", "1.2"):
        for tema in ("dark", "light"):
            pg.evaluate("([d, t]) => { localStorage.setItem('andromeda_design', JSON.stringify(d)); localStorage.setItem('andromeda_theme', JSON.stringify(t)) }", [d, tema])
            pg.reload()
            pg.wait_for_selector("textarea", timeout=20000)
            pg.wait_for_timeout(700)
            malas += revisar(pg, f"chat-{d}-{tema}")
            pg.get_by_role("button", name="Settings").first.click()
            pg.wait_for_timeout(600)
            pg.get_by_role("button", name="Appearance", exact=True).click()
            pg.wait_for_timeout(900)
            malas += revisar(pg, f"apariencia-{d}-{tema}")
            pg.keyboard.press("Escape")
    # VIS-09: trampa de foco real (la instalada por la app) sobre un diálogo modal
    pg.reload()
    pg.wait_for_selector("textarea", timeout=20000)
    pg.wait_for_timeout(500)
    pg.get_by_role("button", name="Settings").first.focus()
    pg.evaluate("window.__zzPrev = document.activeElement")
    assert pg.evaluate("document.activeElement.tagName") == "BUTTON", "no se pudo enfocar el punto de partida"
    pg.evaluate("""() => { const d = document.createElement('div'); d.id = 'zz-modal'; d.setAttribute('role', 'dialog'); d.setAttribute('aria-modal', 'true');
      d.innerHTML = '<button id="zz-a">a</button><button id="zz-b">b</button>'; d.style.cssText = 'position:fixed;top:40px;left:40px;z-index:99999;background:#222'; document.body.appendChild(d) }""")
    pg.wait_for_timeout(300)
    assert pg.evaluate("document.activeElement.id") == "zz-a", "al abrir, el foco no entró en el diálogo"
    ids = []
    for _ in range(5):
        pg.keyboard.press("Tab")
        ids.append(pg.evaluate("document.activeElement.id"))
    pg.keyboard.press("Shift+Tab")
    ids.append(pg.evaluate("document.activeElement.id"))
    assert ids == ["zz-b", "zz-a", "zz-b", "zz-a", "zz-b", "zz-a"], f"el foco se escapó del diálogo: {ids}"
    pg.evaluate("document.getElementById('zz-modal').remove()")
    pg.wait_for_timeout(300)
    fin = pg.evaluate("document.activeElement.tagName + '#' + document.activeElement.id + '.' + document.activeElement.className")
    assert pg.evaluate("document.activeElement === window.__zzPrev"), f"al cerrar, el foco no volvió a su sitio: {fin}"
    print("trampa de foco: ok")
    print(json.dumps([m["id"] for m in malas]))
    assert not malas, "violaciones graves de accesibilidad"
