"""1.2 — gráficos interactivos y animaciones en un navegador real.
Uso: python viz_flow.py <puerto> <carpeta_workspace> <carpeta_capturas>"""
import pathlib
import sys

from playwright.sync_api import sync_playwright

PORT, WS, OUT = sys.argv[1], pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
(WS / "ventas.csv").write_text("region,mes,importe\nNorte,ene,10\nNorte,feb,20\nSur,ene,5\nSur,feb,50\n", encoding="utf-8")


def alturas(ch):
    return ch.locator("rect.ch-fill").evaluate_all("rs => rs.map(r => r.querySelector('title').textContent)")


with sync_playwright() as p:
    b = p.chromium.launch(args=["--disable-3d-apis"])      # sin GPU, el fondo animado (WebGL por software) deja la interfaz a 2-8 fps: se prueba con el fondo fijo
    pg = b.new_page(viewport={"width": 1400, "height": 1000}, accept_downloads=True, device_scale_factor=2)
    errs, pedidos = [], []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.on("request", lambda r: pedidos.append(r.url) if "/api/viz/" in r.url else None)
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)
    pg.locator("textarea").fill("[[viz]] enséñame las ventas")
    pg.keyboard.press("Enter")
    pg.locator(".viz-canvas").nth(1).wait_for(timeout=20000)
    # 1) nada se lee del disco hasta que la persona lo pide
    assert not pedidos, pedidos
    assert pg.locator(".viz-load").count() == 2
    for _ in range(2):
        pg.get_by_role("button", name="Load data").first.click()
        pg.wait_for_timeout(400)
    v = pg.locator(".viz")
    region, mes, linea, fourier, propia = (v.nth(i) for i in range(5))
    assert len(alturas(region)) == 2 and len(alturas(mes)) == 2, (alturas(region), alturas(mes))
    # 2) procedencia a la vista
    region.locator(".viz-prov summary").click()
    assert "SHA-256" in region.locator(".viz-prov").inner_text() and "SELECT" in region.locator(".viz-prov").inner_text()
    # 3) selección enlazada: al elegir Norte, el gráfico por mes enseña solo Norte (10 y 20)
    region.locator("rect.ch-pick", has_text="Norte").click()
    mes.locator("text=Only Norte").wait_for(timeout=5000)
    assert any(x.endswith(": 10€") for x in alturas(mes)) and any(x.endswith(": 20€") for x in alturas(mes)), alturas(mes)
    pg.screenshot(path=str(OUT / "viz-enlazada.png"))
    # 4) preguntar por el dato: va al campo, no se envía solo
    region.get_by_role("button", name="Ask about this value").click()
    assert "Norte" in pg.locator("textarea").first.input_value()
    assert any(x.endswith(": 70€") for x in alturas(mes)), alturas(mes)
    # 5) teclado: recorrer, elegir y salir
    st = linea.locator(".viz-stage")
    st.focus()
    pg.keyboard.press("ArrowRight")
    pg.keyboard.press("ArrowRight")
    assert "feb" in linea.locator("[aria-live]").inner_text()
    pg.keyboard.press("Enter")
    assert linea.get_by_role("button", name="Clear selection").count() == 1
    pg.keyboard.press("Escape")
    assert linea.get_by_role("button", name="Clear selection").count() == 0
    # 6) banda con nombre y anotación
    assert "prediction interval" in linea.locator(".chart-band-note").inner_text() and linea.locator(".ch-note", has_text="Campaña").count() == 1
    # 7) menú: cambiar de tipo, ocultar nombres, exportar
    menu = pg.locator(".ctxm-it")

    def accion(ch, *textos):
        ch.locator(".viz-more").click()
        for t in textos:
            menu.filter(has_text=t).last.click()
    accion(mes, "Show as pie")
    assert mes.locator("path.ch-slice").count() == 2
    accion(region, "Hide names")
    assert "Norte" not in region.inner_text() and "ITEM_1" in region.inner_text(), region.inner_text()
    accion(region, "Show names")
    for fmt in ("PNG", "PowerPoint", "Excel", "CSV", "Word"):
        with pg.expect_download(timeout=15000) as d:
            accion(region, "Export", fmt)
        f = OUT / f"exp-{fmt}{pathlib.Path(d.value.suggested_filename).suffix}"
        d.value.save_as(f)
        assert f.stat().st_size > 30, fmt
    accion(region, "Export", "SVG")                    # el texto lo escribe siempre el backend en Descargas (services/download.js)
    pg.wait_for_timeout(1000)
    svg = next((WS.parent / "Downloads").glob("*.svg*")).read_text(encoding="utf-8")
    assert "<svg" in svg and "class=" not in svg and "Ventas por region" in svg
    # 8) editar con una frase y deshacer
    accion(region, "Change with a sentence")
    region.locator(".viz-input").fill("marca el objetivo de 120")
    pg.keyboard.press("Enter")
    region.locator(".ch-target").wait_for(state="attached", timeout=15000)
    region.get_by_role("button", name="Undo").click()
    assert region.locator(".ch-target").count() == 0
    # 9) animación: parada al llegar, avanza al pulsar, se para sola al final; la escena no válida se ve como código
    assert pg.locator("code", has_text='"nada"').count() == 1
    fourier.scroll_into_view_if_needed()
    tinta = "c => { const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let n = 0; for (let i = 3; i < d.length; i += 4) n += d[i] > 0; return n }"
    assert fourier.locator("canvas").evaluate(tinta) > 3000
    fourier.screenshot(path=str(OUT / "viz-fourier.png"))
    propia.scroll_into_view_if_needed()
    assert propia.locator(".viz-time").inner_text().startswith("0.0")
    pg.evaluate("() => { window.__raf = 0; const o = window.requestAnimationFrame; window.requestAnimationFrame = f => { if (/MotionBlock/.test(new Error().stack)) window.__raf++; return o.call(window, f) } }")
    propia.get_by_role("button", name="Play").click()
    propia.get_by_role("button", name="Play").wait_for(timeout=6000)
    assert propia.locator(".viz-time").inner_text().startswith("2.0"), propia.locator(".viz-time").inner_text()
    n = pg.evaluate("window.__raf")
    assert n > 10
    pg.wait_for_timeout(500)
    assert pg.evaluate("window.__raf") - n == 0, "sigue pidiendo fotogramas en reposo"
    # 10) arrastrar el punto mueve el control
    c = propia.locator("canvas").bounding_box()
    pg.mouse.move(c["x"] + c["width"] / 2, c["y"] + c["height"] / 2)
    pg.mouse.down()
    pg.mouse.move(c["x"] + c["width"] * 0.8, c["y"] + c["height"] / 2, steps=4)
    pg.mouse.up()
    assert abs(float(propia.locator("output").inner_text()) - 80) < 2, propia.locator("output").inner_text()
    with pg.expect_download(timeout=30000) as d:
        propia.scroll_into_view_if_needed()
        accion(propia, "Save the animation")
    d.value.save_as(OUT / "animacion.png")
    assert b"acTL" in (OUT / "animacion.png").read_bytes()[:200]
    print("errs", errs)
    assert not errs, errs
