"""VIS-02: cuántas superficies con desenfoque hay a la vez y dónde. Uso: python glass_flow.py <puerto>
En 1.2 el cristal es solo de controles y navegación (barra lateral y compositor, ≤ 2) y lo que se lee es opaco; con
«Reducir transparencia» no queda ninguna. 1.0/1.1 no se tocan (congelados)."""
import json
import sys

from playwright.sync_api import sync_playwright

PORT = sys.argv[1]
JS = """() => [...document.querySelectorAll('body *')].filter(e => { const c = getComputedStyle(e); const b = c.backdropFilter || c.webkitBackdropFilter;
  return b && b !== 'none' && e.getClientRects().length && c.visibility !== 'hidden' && parseFloat(c.opacity) > 0 })
  .map(e => (typeof e.className === 'string' ? e.className.split(' ')[0] : e.tagName))"""
out = {}
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_context(viewport={"width": 1400, "height": 860}, reduced_motion="reduce").new_page()
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)
    for nombre, red in (("1.2", False), ("1.2-reducida", True)):
        pg.evaluate("(r) => { localStorage.setItem('andromeda_design', JSON.stringify('1.2')); localStorage.setItem('andromeda_reduce_transparency', JSON.stringify(r)) }", red)
        pg.reload()
        pg.wait_for_selector("textarea", timeout=20000)
        pg.wait_for_timeout(700)
        out[nombre + " chat"] = pg.evaluate(JS)
        pg.get_by_role("button", name="Settings").first.click()
        pg.wait_for_timeout(800)
        out[nombre + " ajustes"] = pg.evaluate(JS)
        pg.keyboard.press("Escape")
    b.close()
print(json.dumps(out, ensure_ascii=False))
# La ventana de Ajustes es de cristal a propósito desde el rediseño de la 1.2 (styles/andromeda2.css); con «Reducir transparencia» es opaca.
LECTURA = {"sheet", "cust-sheet", "memf-modal", "card", "cfg-overlay"}
for k, v in out.items():
    if "reducida" in k:
        assert not v, f"{k}: queda desenfoque con transparencia reducida: {v}"
    else:
        assert len(v) <= 2, f"{k}: demasiadas superficies con desenfoque a la vez: {v}"
        assert not (set(v) & LECTURA), f"{k}: contenido de lectura sobre cristal: {v}"
