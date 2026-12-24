"""CODE-02: comandos «/», menciones «@» y acciones locales en Code. Uso: python slash_flow.py <puerto> <proyecto> <capturas>"""
import pathlib
import sys

from playwright.sync_api import expect, sync_playwright

PORT, PROJ, OUT = sys.argv[1], pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
OUT.mkdir(parents=True, exist_ok=True)
(PROJ / "src").mkdir(parents=True, exist_ok=True)
(PROJ / "src" / "app.py").write_text("print('hola')\n", encoding="utf-8")
(PROJ / "README.md").write_text("# Demo\n", encoding="utf-8")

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

    # «/»: lista accesible con teclado, integrados con su descripción
    ta.click(); ta.type("/re")
    expect(pg.get_by_role("listbox", name="Commands")).to_be_visible(timeout=5000)
    # el cuadro es un textarea: no admite role=combobox (axe), la lista se enlaza con aria-controls
    assert ta.get_attribute("aria-haspopup") == "listbox" and ta.get_attribute("aria-controls") == "cmp-list"
    opts = pg.get_by_role("option")
    assert opts.count() >= 2
    assert ta.get_attribute("aria-activedescendant") == "cmp-opt-0"
    pg.keyboard.press("ArrowDown")
    assert ta.get_attribute("aria-activedescendant") == "cmp-opt-1"
    assert opts.nth(1).get_attribute("aria-selected") == "true"
    pg.screenshot(path=str(OUT / "slash-lista.png"))
    pg.keyboard.press("Escape")
    expect(pg.get_by_role("listbox")).to_have_count(0)
    assert ta.get_attribute("aria-controls") is None

    # /help: la ejecuta la interfaz; no se envía nada al modelo (ningún mensaje de usuario)
    ta.fill(""); ta.type("/help"); pg.keyboard.press("Escape"); pg.keyboard.press("Enter")
    expect(pg.locator(".slash-note")).to_contain_text("/review", timeout=5000)
    expect(pg.locator(".slash-note")).to_contain_text("/clear")
    assert pg.locator(".msg-user, [data-role=user]").count() == 0
    assert ta.input_value() == ""

    # «@»: archivos de la carpeta de trabajo; Enter inserta la ruta como texto
    ta.fill(""); ta.type("mira @app")
    expect(pg.get_by_role("listbox", name="Folder files")).to_be_visible(timeout=8000)
    expect(pg.get_by_role("option").first).to_contain_text("@src/app.py")
    pg.keyboard.press("Enter")
    assert ta.input_value() == "mira @src/app.py "
    expect(pg.get_by_role("listbox")).to_have_count(0)
    pg.screenshot(path=str(OUT / "mencion.png"))

    # /plan abre el panel de progreso (acción local) y /clear conserva la conversación
    ta.fill(""); ta.type("/plan"); pg.keyboard.press("Escape"); pg.keyboard.press("Enter")
    assert ta.input_value() == ""
    assert not errs, errs
    b.close()
