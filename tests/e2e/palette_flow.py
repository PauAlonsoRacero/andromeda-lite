"""Recorrido de la paleta de comandos (Ctrl+K) en Chromium. Uso: python palette_flow.py <puerto> <carpeta_capturas>"""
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

    abrir = lambda: (pg.keyboard.press("ControlOrMeta+k"), expect(pg.get_by_role("dialog").get_by_role("combobox")).to_be_focused())   # un humano teclea tras ver la paleta
    pg.keyboard.press("ControlOrMeta+k")
    dlg = pg.get_by_role("dialog", name="Command palette")
    expect(dlg).to_be_visible()
    expect(pg.get_by_role("dialog").get_by_role("combobox")).to_be_focused()
    pg.wait_for_timeout(400)
    pg.screenshot(path=str(OUT / "pal-1-abierta.png"))

    # filtrar y ejecutar: incógnito
    pg.keyboard.type("incognito")
    expect(pg.get_by_role("option")).to_have_count(1)
    pg.keyboard.press("Enter")
    expect(dlg).to_have_count(0)
    assert pg.evaluate("document.body.classList.contains('incognito')"), "incógnito no se activó"

    # la misma acción ahora ofrece salir; navegación con flechas y Enter abre Ajustes → Privacidad
    abrir()
    pg.keyboard.type("privacy")
    pg.keyboard.press("Enter")
    pg.wait_for_timeout(1200)
    pg.screenshot(path=str(OUT / "pal-privacidad.png"))
    expect(pg.get_by_text("What has left your computer")).to_be_visible(timeout=5000)
    pg.keyboard.press("Escape")

    # sin resultados + Escape cierra la paleta (no los ajustes)
    abrir()
    pg.keyboard.type("zzzzqq")
    expect(pg.get_by_text("No results")).to_be_visible()
    pg.keyboard.press("Escape")
    expect(pg.get_by_role("dialog", name="Command palette")).to_have_count(0)

    # atajos documentados dentro de la paleta
    abrir()
    pg.keyboard.type("keyboard")
    pg.keyboard.press("Enter")
    expect(pg.get_by_text("Open the palette")).to_be_visible()
    pg.screenshot(path=str(OUT / "pal-2-atajos.png"))
    # Ctrl+K vuelve a cerrar
    pg.keyboard.press("ControlOrMeta+k")
    expect(pg.get_by_role("dialog", name="Command palette")).to_have_count(0)
    print("errs", errs)
    assert not errs, errs
