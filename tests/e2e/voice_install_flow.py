"""Configuración → Voz: consentimiento, descarga con progreso e instalación del modelo.
Uso: python voice_install_flow.py <puerto> <carpeta_workspace> <carpeta_capturas>"""
import pathlib
import sys

from playwright.sync_api import expect, sync_playwright

PORT, OUT = sys.argv[1], pathlib.Path(sys.argv[3])
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1400, "height": 860})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)      # el arranque deja hecho el onboarding (harness.stack)
    pg.keyboard.press("ControlOrMeta+,")
    pg.wait_for_timeout(500)
    pg.locator("button", has_text="Voice").first.click()
    expect(pg.get_by_text("Model not installed")).to_be_visible()
    pg.get_by_role("button", name="Install voice model…").click()
    dlg = pg.get_by_role("alertdialog", name="Download the voice model?")
    expect(dlg).to_be_visible()
    expect(dlg).to_contain_text("127.0.0.1")
    expect(dlg).to_contain_text("145 MB")
    pg.screenshot(path=str(OUT / "vs-1-consent.png"))
    # «Ahora no»: no se descarga nada
    dlg.get_by_role("button", name="Not now").click()
    expect(dlg).to_have_count(0)
    st = pg.evaluate("fetch('/api/voice/model').then(r => r.json())")
    assert st["job"]["status"] == "idle" and not st["installed"], st
    # Aceptar
    pg.get_by_role("button", name="Install voice model…").click()
    pg.get_by_role("alertdialog").get_by_role("radio", name="tiny").click()
    expect(pg.get_by_role("alertdialog")).to_contain_text("75 MB")
    pg.get_by_role("alertdialog").get_by_role("button", name="Download").click()
    pg.wait_for_function("fetch('/api/voice/model').then(r => r.json()).then(j => j.installed)", timeout=15000)
    pg.wait_for_timeout(800)
    expect(pg.get_by_role("status").filter(has_text="Model installed")).to_contain_text("Model installed")
    pg.screenshot(path=str(OUT / "vs-2-installed.png"))
    pg.get_by_role("button", name="Delete model").click()
    expect(pg.get_by_text("Model not installed")).to_be_visible()
    print("errs", errs)
    assert not errs, errs
