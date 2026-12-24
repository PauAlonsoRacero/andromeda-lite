"""CODE-01: el panel «Ejecutar» sustituye a la página Codex. Uso: python run_flow.py <puerto> <proyecto> <capturas>"""
import pathlib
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
    # Chat: sin «Codex» en la barra lateral y sin entrada de ejecución
    assert "Codex" not in pg.locator(".sidebar, aside, nav").first.inner_text()
    fid = pg.evaluate("""async (path) => { const r = await fetch('/api/code/folders', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({path})}); const d = await r.json(); return d.id || d.folder.id }""", str(PROJ))
    pg.evaluate("(cfg) => localStorage.setItem('andromeda_code_cfg', JSON.stringify(cfg))", {"on": True, "folderId": fid, "profile": "", "permission": "ask", "projectMcp": False})
    pg.reload(); pg.wait_for_selector("textarea", timeout=20000)
    pg.locator(".sb-mode button").nth(1).click()
    expect(pg.get_by_test_id("code-composer-bar")).to_contain_text(PROJ.name, timeout=10000)
    assert "Codex" not in pg.locator("body").inner_text()
    # una sola entrada: «Run» en la lista del panel lateral de Code
    pg.get_by_test_id("code-dock-toggle").click()
    expect(pg.get_by_test_id("code-launch-run")).to_have_count(1)
    pg.get_by_test_id("code-launch-run").click()
    expect(pg.get_by_test_id("code-panel-title")).to_have_text("Run")
    expect(pg.locator(".code-tp .cdx-page")).to_be_visible()
    pg.get_by_role("button", name="Run", exact=True).last.click()          # ejecuta el fragmento de Python de serie
    expect(pg.locator(".cdx-out pre").first).to_contain_text("4", timeout=30000)
    pg.screenshot(path=str(OUT / "panel-ejecutar.png"))
    # la paleta lo ofrece y lo abre
    pg.get_by_test_id("code-dock-toggle").click()
    expect(pg.get_by_test_id("code-panel")).to_have_count(0, timeout=10000)
    pg.locator("body").click(position={"x": 5, "y": 450})
    pg.keyboard.press("ControlOrMeta+k"); pg.get_by_role("dialog").get_by_role("combobox").fill("Run code"); pg.keyboard.press("Enter")
    expect(pg.locator(".code-tp .cdx-page")).to_be_visible(timeout=10000)
    assert not errs, errs
    b.close()
