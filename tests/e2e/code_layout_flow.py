"""UX-001: Andromeda Code en tres columnas, sin solapes ni recortes a 1100×700 y 1440×900.
Uso: python code_layout_flow.py <proyecto> <workspace_por_defecto> <capturas> <puerto_backend>   (mismos argumentos que code_flow.py)

Comprueba en cada tamaño: un único estado vacío (centro) sin carpeta; con carpeta, la conversación ≥ 480 px, la fila del
compositor sin desbordarse ni saltar de línea, el panel plegado en raíl hasta que haya contenido; las pestañas se recorren con
flechas y el separador cambia el ancho con el teclado. NO SE HA EJECUTADO TODAVÍA (preparado en el lote N, sin navegador)."""
import pathlib
import re
import sys

from playwright.sync_api import expect, sync_playwright

PROJ, WS, OUT, PORT = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3]), sys.argv[4]


def sin_desborde(pg, sel):
    """El elemento no se sale de su caja (ni corte horizontal ni segunda fila)."""
    m = pg.locator(sel).first.evaluate("e => ({sw: e.scrollWidth, cw: e.clientWidth, h: e.getBoundingClientRect().height})")
    assert m["sw"] <= m["cw"] + 1, f"{sel} desborda: {m}"
    return m


with sync_playwright() as p:
    b = p.chromium.launch()
    for w, h in ((1100, 700), (1440, 900)):
        pg = b.new_page(viewport={"width": w, "height": h})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(f"http://127.0.0.1:{PORT}/")
        pg.wait_for_selector("textarea", timeout=20000)
        pg.locator(".sb-mode button").nth(1).click()                                    # modo Code
        expect(pg.locator(".code-view")).to_be_visible(timeout=10000)
        expect(pg.locator(".code-side")).to_have_count(0)                               # sin carpeta: ningún panel
        assert pg.locator(".code-empty").count() == 0, "estado vacío duplicado en el panel"
        pg.screenshot(path=str(OUT / f"ux001-{w}x{h}-vacio.png"))
        if not pg.get_by_test_id("code-start-ready").count():
            pg.get_by_role("button", name=re.compile(r"^Folder")).first.click()
            pg.get_by_placeholder("Absolute path of the project folder").fill(str(PROJ))
            pg.get_by_role("button", name="Add", exact=True).click()
        expect(pg.get_by_test_id("code-start-ready")).to_be_visible(timeout=10000)   # carpeta elegida: sin panel hasta abrirlo
        expect(pg.locator(".code-side")).to_have_count(0)
        main = pg.locator(".code-main").bounding_box()
        assert main and main["width"] >= 480, f"la conversación mide {main and main['width']} px a {w}×{h}"
        bar = sin_desborde(pg, ".code-cbar")
        assert bar["h"] < 48, f"la fila del compositor salta de línea: {bar}"
        # Abrir Archivos (lista del panel) y Git («+»), recorrer las pestañas con flechas
        pg.get_by_test_id("code-dock-toggle").click()
        pg.get_by_test_id("code-launch-files").click()
        pg.get_by_test_id("code-panel-add").click()
        pg.get_by_test_id("code-panel-add-git").click()
        pg.wait_for_timeout(500)
        side = pg.locator(".code-side").bounding_box()
        assert side and side["x"] + side["width"] <= w + 1, f"el panel se sale de la ventana: {side}"
        tabs = pg.get_by_role("tab")
        expect(tabs).to_have_count(2)
        tabs.first.focus()
        pg.keyboard.press("ArrowRight")
        expect(pg.get_by_role("tab", name="Git")).to_have_attribute("aria-selected", "true")
        pg.keyboard.press("Home")
        expect(pg.get_by_role("tab", name="Files")).to_have_attribute("aria-selected", "true")
        expect(pg.get_by_role("tabpanel")).to_be_visible()
        sin_desborde(pg, ".code-tabs")
        # Separador: el teclado cambia el ancho sin dejar la conversación por debajo de 480 px
        sep = pg.get_by_test_id("code-panel-sep")
        antes = int(sep.get_attribute("aria-valuenow"))
        sep.focus()
        pg.keyboard.press("Shift+ArrowLeft")
        despues = int(sep.get_attribute("aria-valuenow"))
        assert despues >= antes, (antes, despues)
        assert pg.locator(".code-main").bounding_box()["width"] >= 480
        pg.screenshot(path=str(OUT / f"ux001-{w}x{h}-paneles.png"))
        pg.get_by_test_id("code-dock-toggle").click()                                    # plegar lo quita del todo
        expect(pg.get_by_test_id("code-panel")).to_have_count(0)
        assert not errs, errs
        pg.close()
    b.close()
print("UX-001 layout OK")
