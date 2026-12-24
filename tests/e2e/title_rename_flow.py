"""Título del chat editable en la barra: clic → campo; Enter o clic fuera guarda; Esc cancela; vacío no cambia.
Uso: python title_rename_flow.py <puerto> <carpeta_workspace> <carpeta_capturas>"""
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
    pg.wait_for_selector("textarea", timeout=20000)
    pg.fill("textarea", "Explica qué es una API REST con un ejemplo")
    pg.keyboard.press("Enter")
    pg.wait_for_timeout(2500)
    title = pg.locator("button.crumb-edit")
    expect(title).to_be_visible()
    orig = title.inner_text()
    # Enter guarda
    title.click()
    inp = pg.locator("input.crumb-input")
    expect(inp).to_be_focused()
    inp.fill("Mi API REST")
    pg.keyboard.press("Enter")
    expect(pg.locator("button.crumb-edit")).to_have_text("Mi API REST")
    assert pg.locator("input.crumb-input").count() == 0
    # clic fuera guarda
    pg.locator("button.crumb-edit").click()
    pg.locator("input.crumb-input").fill("Otro nombre")
    pg.mouse.click(700, 500)
    expect(pg.locator("button.crumb-edit")).to_have_text("Otro nombre")
    # Esc cancela
    pg.locator("button.crumb-edit").click()
    pg.locator("input.crumb-input").fill("No debe guardarse")
    pg.keyboard.press("Escape")
    expect(pg.locator("button.crumb-edit")).to_have_text("Otro nombre")
    # vacío no cambia
    pg.locator("button.crumb-edit").click()
    pg.locator("input.crumb-input").fill("   ")
    pg.keyboard.press("Enter")
    expect(pg.locator("button.crumb-edit")).to_have_text("Otro nombre")
    # el nombre persiste en el historial lateral y tras recargar
    pg.reload()
    pg.wait_for_selector("textarea", timeout=20000)
    pg.wait_for_timeout(1200)
    assert "Otro nombre" in pg.locator("aside").inner_text()
    pg.screenshot(path=str(OUT / "title-rename.png"))
    assert not errs, errs
    b.close()
print("ok", orig)
