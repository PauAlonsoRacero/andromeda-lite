"""CODE-06: revisión por archivo de los cambios de un turno (rechazar restaura exacto; conflicto con edición a mano)."""
import pathlib
import sys

from playwright.sync_api import expect, sync_playwright

PORT, PROJ, OUT = sys.argv[1], pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
OUT.mkdir(parents=True, exist_ok=True)
PROJ.mkdir(parents=True, exist_ok=True)
F = PROJ / "existente.txt"
F.write_bytes(b"viejo\r\n")

with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_context(viewport={"width": 1400, "height": 900}).new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)
    fid = pg.evaluate("""async (path) => { const r = await fetch('/api/code/folders', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({path})}); const d = await r.json(); return d.id || d.folder.id }""", str(PROJ))
    pg.evaluate("(cfg) => localStorage.setItem('andromeda_code_cfg', JSON.stringify(cfg))", {"on": True, "folderId": fid, "profile": "", "permission": "accept_edits", "projectMcp": False})
    pg.reload(); pg.wait_for_selector("textarea", timeout=20000)
    pg.locator(".sb-mode button").nth(1).click()
    ta = pg.locator("textarea")
    expect(ta).to_be_enabled(timeout=15000)
    ta.click(); ta.type("[[aprobar]] cambia existente.txt"); pg.keyboard.press("Enter")
    for _ in range(80):
        if F.read_bytes() == b"nuevo\n":
            break
        pg.wait_for_timeout(250)
    assert F.read_bytes() == b"nuevo\n"
    pg.get_by_test_id("code-dock-toggle").click()                       # primero sale el resumen: Hilos, Contexto y paneles
    pg.get_by_test_id("code-launch-changes").click()
    cp = pg.locator(".code-cp").first
    expect(cp).to_be_visible(timeout=20000)
    cp.click()
    row = pg.get_by_test_id("review-file")
    expect(row).to_have_count(1)
    expect(row).to_have_attribute("data-state", "pending")
    expect(pg.get_by_test_id("review-summary")).to_contain_text("0 of 1")
    pg.screenshot(path=str(OUT / "revision.png"))
    # el usuario edita a mano después → rechazar avisa del conflicto y no pierde nada
    F.write_bytes(b"a mano\n")
    pg.get_by_test_id("review-reject").click()
    expect(pg.get_by_test_id("review-conflict")).to_be_visible(timeout=10000)
    assert F.read_bytes() == b"a mano\n"
    pg.get_by_test_id("review-force").click()
    expect(pg.get_by_test_id("review-state")).to_have_text("Rejected (restored)", timeout=10000)
    assert F.read_bytes() == b"viejo\r\n"               # hash idéntico al original (incluidos los \r\n)
    assert not errs, errs
    b.close()
