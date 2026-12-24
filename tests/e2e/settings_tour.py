"""Recorre TODAS las secciones de Configuración en 1.0 oscuro, 1.1 oscuro y 1.1 claro: sin errores de JS, sin
desbordes horizontales y con captura de cada una. Uso: python settings_tour.py <puerto> <ws> <capturas>"""
import os
import pathlib
import sys

from playwright.sync_api import sync_playwright

PORT, OUT = sys.argv[1], pathlib.Path(sys.argv[3])
VARIANTS = [("10-dark", "1.0", "dark"), ("11-dark", "1.1", "dark"), ("11-light", "1.1", "light")]
with sync_playwright() as p:
    b = p.chromium.launch(args=["--disable-3d-apis"])      # sin GPU, el fondo animado (WebGL por software) deja la interfaz a 2-8 fps: se prueba con el fondo fijo
    pg = b.new_page(viewport={"width": 1400, "height": 900})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_timeout(1200)
    pg.evaluate("""async () => { const t = (await (await fetch('/')).text()).match(/andromeda-session-token[^>]*content="([^"]+)"/);
      const h = {'Content-Type': 'application/json'}; if (t) h['X-Andromeda-Token'] = t[1];
      await fetch('/api/uistate/onboarding_done', {method: 'PUT', headers: h, body: JSON.stringify({value: 'true'})}) }""")
    bad = []
    for tag, design, theme in VARIANTS:
        pg.evaluate(f"localStorage.setItem('andromeda_design', JSON.stringify('{design}')); localStorage.setItem('andromeda_theme', JSON.stringify('{theme}'))")
        pg.reload()
        pg.locator("textarea[data-composer]").wait_for(timeout=15000)
        pg.keyboard.press("ControlOrMeta+,")
        pg.locator(".cfg-item").nth(11).wait_for(state="attached", timeout=15000)
        n = pg.locator(".cfg-item").count()
        assert n >= 12, n
        for i in range(n):
            item = pg.locator(".cfg-item").nth(i)
            name = item.inner_text().strip()
            item.click()
            pg.wait_for_timeout(150)   # el desbordamiento se mide tras el cambio de sección; 450 ms eran solo para las capturas
            over = pg.locator(".cfg-content").evaluate("c => c.scrollWidth - c.clientWidth")
            if over > 1:
                bad.append((tag, name, over))
            if os.environ.get("KEEP_SHOTS"):
                pg.screenshot(path=str(OUT / f"cfg-{tag}-{i:02d}.png"))
        pg.keyboard.press("Escape")
        pg.locator(".cfg-item").first.wait_for(state="detached", timeout=15000)   # reabrir mientras se cierra no abre nada
    # Buscador de la barra lateral
    pg.keyboard.press("ControlOrMeta+,")
    pg.locator(".cfg-item").first.wait_for()
    pg.get_by_role("searchbox").fill("sound")
    assert pg.locator(".cfg-item").count() == 1
    pg.get_by_role("searchbox").fill("zzzz")
    assert pg.locator(".cfg-item").count() == 0 and pg.locator(".cfg-none").is_visible()
    print("overflow", bad, "errs", errs)
    assert not errs, errs
    assert not bad, bad
