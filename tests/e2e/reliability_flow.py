"""Ficha de fiabilidad del modelo (Ajustes → Modelos de IA). Uso: python reliability_flow.py <puerto> <capturas>"""
import pathlib
import sys

from playwright.sync_api import expect, sync_playwright

PORT, OUT = sys.argv[1], pathlib.Path(sys.argv[2])
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1400, "height": 860})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)      # el arranque deja hecho el onboarding (harness.stack)
    pg.keyboard.press("ControlOrMeta+,")            # la ficha vive en Ajustes → Modelos de IA (ya no en el menú de potencia)
    pg.wait_for_timeout(500)
    pg.locator(".cfg-nav [data-section=models]").click()
    if pg.request.get(f"http://127.0.0.1:{PORT}/api/edition").json()["edition"] == "lite":
        # Lite muestra los niveles de potencia. La ficha de herramientas solo existe en Pro.
        pg.wait_for_load_state("networkidle")       # la sección se repinta al llegar los datos; leer antes daba etiquetas vacías
        lite = pg.locator(".llm-lite")
        expect(lite).to_be_visible()
        expect(lite.locator("select.mac-select")).to_have_count(4)
        expect(lite.locator(".llm-hw")).to_have_count(0)
        # la lista se repinta al llegar los datos: se espera a que las cuatro etiquetas estén a la vez, no se lee una sola foto
        pg.wait_for_function("""()=>{const l=[...document.querySelectorAll('.llm-lite select.mac-select')].map(e=>e.getAttribute('aria-label'));
            return l.length===4 && l.every(Boolean) && new Set(l).size===4}""", timeout=10000)
        pg.screenshot(path=str(OUT / "niveles-lite.png"))
        assert not errs, errs
    else:
        rel = pg.locator(".rel")
        expect(rel).to_contain_text("Not tested", timeout=10000)
        pg.screenshot(path=str(OUT / "rel-1.png"))
        rel.get_by_role("button", name="Test now").click()
        expect(rel).to_contain_text("Tools:", timeout=60000)          # sea cual sea el veredicto, la prueba termina y se muestra
        expect(rel.get_by_role("button", name="Run again")).to_be_visible()
        pg.screenshot(path=str(OUT / "rel-2.png"))
        print("veredicto:", rel.inner_text().replace("\n", " "), "errs", errs)
        assert not errs, errs
