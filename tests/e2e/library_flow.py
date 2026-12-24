"""Biblioteca con la ventana pequeña: nada se sale, nada cambia de fila y todo sigue a la vista (1.2).
Uso: python library_flow.py <puerto> <carpeta_workspace> <carpeta_capturas>"""
import pathlib
import sys

from playwright.sync_api import expect, sync_playwright

PORT, WS, OUT = sys.argv[1], pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
for name in ("notas.txt", "app.py", "presupuesto-2027-version-final-revisada-por-el-equipo.csv"):
    (WS / name).write_text("contenido\n" * 20)

# Elementos cuyo borde queda fuera de la página o de un contenedor que los recorta.
FUERA = """() => { const page = document.querySelector('.art2-page'), lim = page.getBoundingClientRect(), r = [];
  for (const e of page.querySelectorAll('button, .art2-card, .art2-foot, .art2-name, .cust-title')) {
    const b = e.getBoundingClientRect(); if (!b.width) continue;
    if (b.right > lim.right + 1 || b.left < lim.left - 1) r.push(e.className + ' ' + Math.round(b.right - lim.right)) }
  if (page.scrollWidth > page.clientWidth + 1) r.push('scroll horizontal');
  return r }"""

with sync_playwright() as p:
    b = p.chromium.launch()
    for locale in ("en-US", "de-DE"):
        pg = b.new_page(viewport={"width": 1280, "height": 860}, locale=locale)
        errs = []
        pg.on("pageerror", lambda e, errs=errs: errs.append(str(e)))
        pg.goto(f"http://127.0.0.1:{PORT}/")
        pg.wait_for_selector("textarea", timeout=20000)
        pg.evaluate("window.dispatchEvent(new CustomEvent('andromeda:go-tab', {detail: 'artifacts'}))")
        expect(pg.locator(".art2-card")).to_have_count(3)
        toggle = pg.locator(".lib-heading > .mac-iconbtn").nth(1)
        for view in ("grid", "list"):
            for w in (1280, 1000, 860, 760, 620, 480, 400):
                pg.set_viewport_size({"width": w, "height": 860})
                pg.wait_for_timeout(350)
                assert not pg.evaluate(FUERA), (locale, view, w, pg.evaluate(FUERA))
                # Los botones de ordenar, vista y actualizar comparten línea con el título.
                tops = pg.evaluate("[...document.querySelectorAll('.lib-heading > *')].map(e => { const r = e.getBoundingClientRect(); return (r.top + r.bottom) / 2 })")
                assert max(tops) - min(tops) < 6, (locale, view, w, tops)
                expect(pg.locator(".art-create-tile")).to_have_count(7)
            pg.screenshot(path=str(OUT / f"lib-{locale}-{view}.png"))
            pg.set_viewport_size({"width": 1280, "height": 860})
            toggle.click()
        assert not errs, errs
        pg.close()
