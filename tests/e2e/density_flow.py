"""VIS-04: las dos densidades en las pantallas principales. Uso: python density_flow.py <puerto> <carpeta_capturas>
Comprueba que la compacta solo cambia espacios (los tamaños de letra son idénticos y nunca bajan de 10.5 px) y que
de verdad reduce algo; guarda una captura por pantalla y densidad."""
import json
import pathlib
import sys

from playwright.sync_api import sync_playwright

PORT, OUT = sys.argv[1], pathlib.Path(sys.argv[2])
OUT.mkdir(parents=True, exist_ok=True)
JS = """() => [...document.querySelectorAll('body *')].filter(e => e.offsetParent && e.childNodes.length && [...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim()))
  .slice(0, 3000).map(e => { const c = getComputedStyle(e); return [parseFloat(c.fontSize), c.paddingTop, c.paddingBottom, c.marginBottom] })"""
res = {}
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_context(viewport={"width": 1400, "height": 860}, reduced_motion="reduce").new_page()
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)
    for dens in ("comfortable", "compact"):
        pg.evaluate("(c) => localStorage.setItem('andromeda_compact', JSON.stringify(c))", dens == "compact")
        pg.reload()
        pg.wait_for_selector("textarea", timeout=20000)
        pg.wait_for_timeout(600)
        assert pg.evaluate("document.body.dataset.density") == dens
        res[f"{dens}-chat"] = pg.evaluate(JS)
        pg.screenshot(path=str(OUT / f"dens-{dens}-chat.png"))
        pg.get_by_role("button", name="Settings").first.click()
        pg.wait_for_timeout(500)
        for sec in ("General", "Privacy and security"):
            pg.get_by_role("button", name=sec, exact=True).click()
            pg.wait_for_timeout(800)
            res[f"{dens}-{sec}"] = pg.evaluate(JS)
            pg.screenshot(path=str(OUT / f"dens-{dens}-{sec.split()[0].lower()}.png"))
        pg.get_by_role("tab", name="Security", exact=True).click()
        pg.wait_for_selector(".sec-view .pv-table", timeout=10000)
        res[f"{dens}-security"] = pg.evaluate(JS)
        pg.screenshot(path=str(OUT / f"dens-{dens}-security.png"))
        pg.keyboard.press("Escape")
    b.close()

out = {}
for k in ("chat", "General", "Privacy and security", "security"):
    a, c = res[f"comfortable-{k}"], res[f"compact-{k}"]
    out[k] = {"min_font": min(x[0] for x in a + c), "mismas_letras": sorted({x[0] for x in a}) == sorted({x[0] for x in c}),
              "cambia_espacio": sorted(map(tuple, a)) != sorted(map(tuple, c))}
print(json.dumps(out, ensure_ascii=False))
assert all(v["min_font"] >= 10.5 for v in out.values()), "texto por debajo del mínimo legible"
assert all(v["mismas_letras"] for v in out.values()), "la densidad compacta no debe cambiar tamaños de letra"
assert out["security"]["cambia_espacio"] and out["Privacy and security"]["cambia_espacio"], "la compacta no reduce espacios"
