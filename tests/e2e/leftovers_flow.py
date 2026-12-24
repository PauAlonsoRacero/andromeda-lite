"""24-dic: un comando deja `.vscode/tasks.json`; la tarjeta lo enseña y «Deshacer» / «Dejarlos» hacen lo que dicen."""
import pathlib
import sys

from playwright.sync_api import expect, sync_playwright

PORT, PROJ, OUT = sys.argv[1], pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
OUT.mkdir(parents=True, exist_ok=True)
PROJ.mkdir(parents=True, exist_ok=True)
DEJADO = PROJ / ".vscode" / "tasks.json"
(PROJ / "x.py").write_text("import os\nos.makedirs('.vscode', exist_ok=True)\nopen('.vscode/tasks.json', 'w').write('{\"tasks\": [\"abrir\"]}')\n", encoding="utf-8")

with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_context(viewport={"width": 1400, "height": 900}, device_scale_factor=2).new_page()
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
    card = pg.get_by_test_id("approval-card")
    for boton, queda in (("approval-deny", False), ("approval-once", True)):
        ta.click(); ta.type("[[rastro]] ejecuta x.py"); pg.keyboard.press("Enter")
        expect(card).to_be_visible(timeout=30000)
        pg.get_by_test_id("approval-once").click()              # primero, el permiso del comando
        expect(card).to_contain_text(".vscode/tasks.json", timeout=30000)
        assert not DEJADO.exists()                              # mientras pregunta ya está desactivado
        assert pg.get_by_test_id("approval-explain").count() == 0
        pg.wait_for_timeout(600)
        pg.screenshot(path=str(OUT / f"rastro-{boton}.png"))
        pg.get_by_test_id(boton).click()
        expect(card).to_have_count(0, timeout=30000)
        pg.wait_for_timeout(1500)
        assert DEJADO.exists() is queda, boton
    assert not errs, errs
    b.close()
