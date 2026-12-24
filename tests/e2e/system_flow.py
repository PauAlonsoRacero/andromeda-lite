"""Sistema: icono de equipo con punto, popover con barras, panel con gráficos en vivo y cierre de la conexión.
Uso: python system_flow.py <puerto> <carpeta_workspace> <carpeta_capturas>"""
import pathlib
import sys

from playwright.sync_api import expect, sync_playwright

PORT, OUT = sys.argv[1], pathlib.Path(sys.argv[3])
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1300, "height": 860})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    streams = []
    pg.on("request", lambda r: streams.append(r.url) if "/api/system/stream" in r.url else None)
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)
    btn = pg.locator(".sm-ind-btn")
    expect(btn).to_be_visible()
    assert not streams, "sin panel abierto no debe haber flujo de medición"
    btn.click()
    expect(pg.locator(".sm-pop")).to_be_visible()
    expect(pg.locator(".sm-mini")).to_have_count(2, timeout=8000)   # CPU y RAM (sin GPU en el entorno de pruebas)
    pg.keyboard.press("Escape")
    pg.keyboard.press("ControlOrMeta+,")
    pg.locator(".cfg-nav [data-section=general]").click()
    pg.locator("[data-merged=device] select").first.click()
    pg.locator(".choice-pop").get_by_role("option", name="Mini PC").click()
    assert pg.evaluate("localStorage.getItem('andromeda_chassis_override')").strip('"') == "minipc"
    pg.keyboard.press("Escape")
    btn.click()
    pg.screenshot(path=str(OUT / "sys-1-popover.png"))
    pg.locator(".sm-pop-go").click()
    expect(pg.locator(".sm-modal")).to_be_visible()
    expect(pg.locator(".sm-chart").first).to_be_visible(timeout=10000)
    pg.wait_for_timeout(4500)                                          # unas cuantas muestras
    assert streams, "el panel abierto debe abrir el flujo"
    expect(pg.locator(".sm-conn.live")).to_be_visible()
    assert pg.locator(".sm-line").first.get_attribute("d"), "la línea debe tener datos"
    pg.locator(".sm-chart svg").first.hover()
    expect(pg.locator(".sm-when").first).to_be_visible()
    # la isla de botones de ventana sigue por encima del velo
    assert pg.evaluate("parseInt(getComputedStyle(document.querySelector('.tl-island') || document.body).zIndex || 0) > parseInt(getComputedStyle(document.querySelector('.sys-overlay')).zIndex)") or not pg.locator(".tl-island").count()
    pg.screenshot(path=str(OUT / "sys-2-panel.png"), full_page=False)
    pg.locator(".sm-modal").evaluate("e => e.scrollTo(0, e.scrollHeight)")
    pg.screenshot(path=str(OUT / "sys-3-panel-bottom.png"))
    pg.get_by_role("button", name="Show processes").or_(pg.get_by_role("button", name="Mostrar procesos")).first.click()
    expect(pg.locator(".sm-card .sheet-kv").first).to_be_visible(timeout=5000)
    pg.keyboard.press("Escape")
    pg.mouse.click(10, 400)
    expect(pg.locator(".sm-modal")).to_have_count(0, timeout=3000)
    print("errs", errs)
    assert not errs, errs
