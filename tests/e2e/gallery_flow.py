"""VIS-10: capturas por componente de la galería de desarrollo. Uso: python gallery_flow.py <url_base> <carpeta_salida> [axe.min.js]
Para cada combinación de diseño y tema guarda una PNG por `[data-gal]` y, si se da axe, comprueba que no haya violaciones
graves en la galería (todos los estados de VIS-05 incluidos)."""
import json
import pathlib
import sys

from playwright.sync_api import sync_playwright

BASE, OUT = sys.argv[1].rstrip("/"), pathlib.Path(sys.argv[2])
AXE = pathlib.Path(sys.argv[3]) if len(sys.argv) > 3 else None
COMBOS = [("1.0", "dark"), ("1.1", "dark"), ("1.2", "dark"), ("1.2", "light")]
# Contrastes insuficientes declarados (no ocultos). Hoy ninguno en ningún diseño.
CONOCIDAS: dict = {}   # 15-nov: corregidos .cust-add (1.0/1.1) y .banner-error (1.1 oscuro)
graves = []
with sync_playwright() as p:
    b = p.chromium.launch()
    for d, th in COMBOS:
        ctx = b.new_context(viewport={"width": 1200, "height": 900}, reduced_motion="reduce", device_scale_factor=1, bypass_csp=True)
        pg = ctx.new_page()
        pg.goto(f"{BASE}/#/__gallery?design={d}&theme={th}")
        pg.wait_for_selector("[data-gal='context-meter']", timeout=20000)
        pg.evaluate("document.fonts.ready")
        pg.wait_for_timeout(500)
        carpeta = OUT / f"{d}-{th}"
        carpeta.mkdir(parents=True, exist_ok=True)
        for el in pg.query_selector_all("[data-gal]"):
            el.screenshot(path=str(carpeta / f"{el.get_attribute('data-gal')}.png"), animations="disabled", caret="hide")
        if AXE:
            pg.add_script_tag(path=str(AXE))
            res = pg.evaluate("async () => (await axe.run(document.querySelector('.gal'), {resultTypes: ['violations']})).violations.map(v => ({id: v.id, impact: v.impact, n: v.nodes.length, t: v.nodes.slice(0,14).map(n => n.target.join(' ') + (n.any[0] && n.any[0].data && n.any[0].data.fgColor ? ' ' + n.any[0].data.fgColor + '/' + n.any[0].data.bgColor + ' ' + n.any[0].data.contrastRatio : ''))}))")
            graves += [dict(v, combo=f"{d}-{th}") for v in res
                       if v["impact"] in ("serious", "critical") and (f"{d}-{th}", v["id"]) not in CONOCIDAS]
        ctx.close()
    b.close()
print(json.dumps({"graves": graves}, ensure_ascii=False))
assert not graves, "violaciones graves de accesibilidad en la galería"
