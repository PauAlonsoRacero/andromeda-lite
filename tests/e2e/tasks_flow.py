"""CODE-08: el panel de tareas muestra el trabajo, sobrevive a recargar y Cancelar lo cancela de verdad."""
import pathlib
import sys

from playwright.sync_api import expect, sync_playwright

PORT, PROJ, OUT = sys.argv[1], pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
OUT.mkdir(parents=True, exist_ok=True)
PROJ.mkdir(parents=True, exist_ok=True)
(PROJ / "existente.txt").write_bytes(b"viejo\n")

with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_context(viewport={"width": 1400, "height": 900}).new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)
    fid = pg.evaluate("""async (path) => { const r = await fetch('/api/code/folders', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({path})}); const d = await r.json(); return d.id || d.folder.id }""", str(PROJ))
    pg.evaluate("(cfg) => localStorage.setItem('andromeda_code_cfg', JSON.stringify(cfg))", {"on": True, "folderId": fid, "profile": "", "permission": "default", "projectMcp": False})
    pg.reload(); pg.wait_for_selector("textarea", timeout=20000)
    pg.locator(".sb-mode button").nth(1).click()
    ta = pg.locator("textarea")
    expect(ta).to_be_enabled(timeout=15000)
    ta.click(); ta.type("[[aprobar]] cambia existente.txt"); pg.keyboard.press("Enter")   # queda esperando aprobación
    pg.get_by_test_id("code-dock-toggle").click()
    pg.get_by_test_id("code-launch-tasks").click()
    item = pg.get_by_test_id("task-item").first
    expect(item).to_be_visible(timeout=20000)
    expect(item).to_have_attribute("data-status", "waiting_approval", timeout=20000)
    expect(pg.get_by_test_id("task-budget")).to_contain_text("/")
    pg.screenshot(path=str(OUT / "tareas.png"))
    # recargar la página: la lista vuelve del servidor
    pg.reload(); pg.wait_for_selector("textarea", timeout=20000)
    pg.locator(".sb-mode button").nth(1).click()
    pg.get_by_test_id("code-dock-toggle").click()
    pg.get_by_test_id("code-launch-tasks").click()
    item = pg.get_by_test_id("task-item").first
    expect(item).to_be_visible(timeout=20000)
    pg.get_by_test_id("task-cancel").first.click()
    expect(pg.get_by_test_id("task-item").first).to_have_attribute("data-status", "cancelled", timeout=20000)
    expect(pg.get_by_test_id("task-cancel")).to_have_count(0)
    assert (PROJ / "existente.txt").read_bytes() == b"viejo\n"     # cancelar no deja el cambio a medias
    assert not errs, errs
    b.close()
