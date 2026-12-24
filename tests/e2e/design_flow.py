"""VIS-01: estilos calculados de 1.0, 1.1 y 1.2 en Chromium. Uso: python design_flow.py <puerto> <salida.json>
Para cada diseño guarda las clases de <body> y una lista fija de propiedades calculadas de elementos clave. Es la «captura» de
línea base: más estable que los píxeles (no depende del antialiasing ni de la hora) y detecta cualquier cambio de aspecto."""
import json
import sys

from playwright.sync_api import sync_playwright

PORT, OUT = sys.argv[1], sys.argv[2]
SEL = ["body", "header", "aside", "textarea", ".sb-nav", ".sb-chat", ".sb-section", ".welcome-title", "header button"]
PROPS = ["color", "background-color", "background-image", "border-top-left-radius", "border-top-width", "border-top-color",
         "box-shadow", "font-family", "font-size", "font-weight", "letter-spacing", "padding-top", "padding-left",
         "backdrop-filter", "height"]
out = {}
with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 1400, "height": 860}, reduced_motion="reduce")
    pg = ctx.new_page()
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)
    for d in ("1.0", "1.1", "1.2"):
        pg.evaluate("(d) => { localStorage.setItem('andromeda_design', JSON.stringify(d)); localStorage.setItem('andromeda_theme', JSON.stringify('dark')) }", d)
        pg.reload()
        pg.wait_for_selector("textarea", timeout=20000)
        pg.wait_for_timeout(900)
        out[d] = pg.evaluate("""([sel, props]) => {
          const r = {body_classes: [...document.body.classList].filter(c => c.startsWith('design-')).sort()}
          for (const s of sel) { const e = document.querySelector(s); if (!e) { r[s] = null; continue }
            const cs = getComputedStyle(e); r[s] = Object.fromEntries(props.map(k => [k, cs.getPropertyValue(k)])) }
          return r }""", [SEL, PROPS])
    b.close()
pathlib_out = open(OUT, "w", encoding="utf-8")
json.dump(out, pathlib_out, indent=1, ensure_ascii=False)
pathlib_out.close()
print("ok")
