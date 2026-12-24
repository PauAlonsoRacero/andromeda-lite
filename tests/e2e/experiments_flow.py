"""UI-04: selector animado de Experimentos. Uso: python experiments_flow.py <puerto> <carpeta_capturas>
Mide que la píldora se desliza SOLO con transform (ancho/posición de layout intactos), que con movimiento reducido no hay
transición, y que las pestañas se manejan con el teclado (roving tabindex)."""
import json
import pathlib
import sys

from playwright.sync_api import sync_playwright

PORT, OUT = sys.argv[1], pathlib.Path(sys.argv[2])
OUT.mkdir(parents=True, exist_ok=True)
THUMB = "() => { const t = document.querySelector('.exp-thumb'); const c = getComputedStyle(t); const r = t.getBoundingClientRect(); return {tr: c.transform, tp: c.transitionProperty, left: t.offsetLeft, w: t.offsetWidth, x: r.x} }"


def abrir(pg):
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)
    pg.get_by_role("button", name="Settings").first.click()
    pg.get_by_role("button", name="Experiments", exact=True).click()
    pg.wait_for_selector(".exp-tabs", timeout=10000)
    pg.wait_for_timeout(500)


res = {}
with sync_playwright() as p:
    b = p.chromium.launch()
    # 1) Con movimiento: la píldora anima transform y nada más
    pg = b.new_context(viewport={"width": 1300, "height": 820}).new_page()
    abrir(pg)
    a0 = pg.evaluate(THUMB)
    assert a0["tp"] == "transform", a0
    pg.screenshot(path=str(OUT / "exp-ab.png"))
    # Determinista (el rAF de un Chromium sin GPU va a saltos): se coge la transición CSS real con la Web Animations API,
    # se comprueba que es solo de transform y se coloca a mitad de recorrido para medir la posición intermedia.
    info = pg.evaluate("""() => {
      const t = document.querySelector('.exp-thumb')
      document.querySelectorAll('.exp-tabs button')[1].click()
      return new Promise((res) => requestAnimationFrame(() => requestAnimationFrame(() => {
        const an = t.getAnimations().filter(a => a.transitionProperty)
        const props = an.map(a => a.transitionProperty), dur = an.map(a => a.effect.getTiming().duration)
        an.forEach(a => { a.pause(); a.currentTime = a.effect.getTiming().duration * .5 })
        const mid = t.getBoundingClientRect().x
        an.forEach(a => a.finish())
        res({ props, dur, mid, left: t.offsetLeft, w: t.offsetWidth })
      })))
    }""")
    a1 = pg.evaluate(THUMB)
    assert info["props"] == ["transform"], info                      # solo transform: nada de left/width/all
    assert info["dur"] == [280], info                                # lo que dura el token --ui-in
    assert info["left"] == a0["left"] and info["w"] == a0["w"], "el layout no se toca"
    assert a0["x"] < info["mid"] < a1["x"], ("a mitad de recorrido está entre las dos pestañas", a0, info, a1)
    assert a1["x"] > a0["x"] + a0["w"] * .8
    pg.screenshot(path=str(OUT / "exp-registro.png"))
    # 2) Teclado: roving tabindex y flechas
    tabs = pg.locator(".exp-tabs [role=tab]")
    assert [tabs.nth(i).get_attribute("tabindex") for i in range(2)] == ["-1", "0"]
    tabs.nth(1).focus()
    pg.keyboard.press("ArrowLeft")
    pg.wait_for_timeout(200)
    assert tabs.nth(0).get_attribute("aria-selected") == "true" and pg.evaluate("document.activeElement.id") == "exp-tab-ab"
    pg.keyboard.press("End")
    assert tabs.last.get_attribute("aria-selected") == "true"
    pg.keyboard.press("Home")
    assert tabs.nth(0).get_attribute("aria-selected") == "true"
    assert pg.locator("#exp-body[role=tabpanel]").get_attribute("aria-labelledby") == "exp-tab-ab"
    # 3) Movimiento reducido: sin transición
    pg2 = b.new_context(viewport={"width": 1300, "height": 820}, reduced_motion="reduce").new_page()
    abrir(pg2)
    pg2.locator(".exp-tabs button").nth(1).click()
    pg2.wait_for_timeout(30)
    r1 = pg2.evaluate("() => getComputedStyle(document.querySelector('.exp-thumb')).transitionDuration")
    assert all(float(x.strip().rstrip("s")) <= .001 for x in r1.split(",")), r1   # 0 s (o el 1e-5 s del reset global)
    res = {"ok": True}
    b.close()
print(json.dumps(res))
