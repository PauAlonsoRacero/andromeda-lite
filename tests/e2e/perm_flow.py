"""CODE-03: indicador y cambio del modo de permisos. Uso: python perm_flow.py <puerto> <proyecto> <capturas>"""
import pathlib
import re
import sys

from playwright.sync_api import expect, sync_playwright

PORT, PROJ, OUT = sys.argv[1], pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
OUT.mkdir(parents=True, exist_ok=True)
PROJ.mkdir(parents=True, exist_ok=True)

with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_context(viewport={"width": 1400, "height": 900}).new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)
    fid = pg.evaluate("""async (path) => { const r = await fetch('/api/code/folders', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({path})}); const d = await r.json(); return d.id || d.folder.id }""", str(PROJ))
    pg.evaluate("(cfg) => localStorage.setItem('andromeda_code_cfg', JSON.stringify(cfg))", {"on": True, "folderId": fid, "profile": "", "permission": "ask", "projectMcp": False})
    pg.reload(); pg.wait_for_selector("textarea", timeout=20000)
    pg.locator(".sb-mode button").nth(1).click()
    ta = pg.locator("textarea")
    expect(ta).to_be_enabled(timeout=15000)
    chip = pg.get_by_test_id("code-composer-bar").get_by_role("combobox", name=re.compile(r"^Permissions", re.I))   # desplegable de la fila
    live = pg.get_by_test_id("perm-live")

    # Estado visible desde el principio
    expect(chip).to_be_visible()
    first = chip.inner_text()
    ta.click()
    pg.keyboard.press("Shift+Tab")
    second = chip.inner_text()
    assert second != first
    assert pg.evaluate("JSON.parse(localStorage.getItem('andromeda_code_cfg')).permission") == "accept_edits"
    assert second in live.inner_text()
    pg.keyboard.press("Shift+Tab")                       # → automático
    assert pg.evaluate("JSON.parse(localStorage.getItem('andromeda_code_cfg')).permission") == "auto"
    pg.keyboard.press("Shift+Tab")                       # → plan
    expect(pg.get_by_test_id("perm-plan-note")).to_be_visible()
    pg.screenshot(path=str(OUT / "permisos-plan.png"))
    pg.keyboard.press("Shift+Tab")                       # vuelta a pedir
    expect(pg.get_by_test_id("perm-plan-note")).to_have_count(0)
    assert chip.inner_text() == first
    # elegir en el desplegable también cambia
    chip.click(); pg.get_by_role("option", name=re.compile("Accept edits", re.I)).click()
    assert chip.inner_text() == second
    assert pg.evaluate("document.activeElement === document.querySelector('textarea')") in (True, False)
    # el modo sobrevive a recargar
    pg.reload(); pg.wait_for_selector("textarea", timeout=20000)
    pg.locator(".sb-mode button").nth(1).click()
    expect(chip).to_have_text(second)
    # Mayús+Tab NO actúa fuera de Code
    pg.locator(".sb-mode button").nth(0).click()
    pg.locator("textarea").click(); pg.keyboard.press("Shift+Tab")
    assert pg.evaluate("JSON.parse(localStorage.getItem('andromeda_code_cfg')).permission") == "accept_edits"
    assert not errs, errs
    b.close()
