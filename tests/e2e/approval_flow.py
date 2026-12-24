"""CODE-05: tarjeta de aprobación (destino y argumentos exactos, diff completo, huella, una vez / sesión / denegar y explicar)."""
import pathlib
import sys

from playwright.sync_api import expect, sync_playwright

PORT, PROJ, OUT = sys.argv[1], pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
OUT.mkdir(parents=True, exist_ok=True)
PROJ.mkdir(parents=True, exist_ok=True)
(PROJ / "existente.txt").write_text("viejo\n", encoding="utf-8")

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

    # 1.º turno: denegar y explicar → el archivo no cambia
    ta.click(); ta.type("[[aprobar]] cambia existente.txt"); pg.keyboard.press("Enter")
    card = pg.get_by_test_id("approval-card")
    expect(card).to_be_visible(timeout=30000)
    expect(card).to_have_attribute("data-kind", "file")
    assert "existente.txt" in card.locator("[data-row=dest]").inner_text()
    diff = pg.get_by_test_id("approval-diff").inner_text()
    assert "-viejo" in diff and "+nuevo" in diff
    assert card.locator(".apc-fp code").inner_text().strip()
    pg.screenshot(path=str(OUT / "aprobacion.png"))
    pg.get_by_test_id("approval-explain").click()
    pg.get_by_test_id("approval-note").fill("no toques ese archivo")
    pg.get_by_test_id("approval-deny-send").click()
    expect(card).to_have_count(0, timeout=30000)
    pg.wait_for_timeout(1500)
    assert (PROJ / "existente.txt").read_text(encoding="utf-8") == "viejo\n"

    # 2.º turno: permitir una vez → se ejecuta EXACTAMENTE lo mostrado
    ta.click(); ta.type("[[aprobar]] otra vez"); pg.keyboard.press("Enter")
    expect(card).to_be_visible(timeout=30000)
    assert pg.get_by_test_id("approval-session").count() == 1       # dentro del proyecto: se ofrece «en esta sesión»
    pg.get_by_test_id("approval-once").click()
    expect(card).to_have_count(0, timeout=30000)
    for _ in range(40):
        if (PROJ / "existente.txt").read_text(encoding="utf-8") == "nuevo\n":
            break
        pg.wait_for_timeout(250)
    assert (PROJ / "existente.txt").read_text(encoding="utf-8") == "nuevo\n"
    assert not errs, errs
    b.close()
