"""CODE-09: menú de sesión — vista/estilo, bifurcar (carpeta elegida, secretos tapados), archivar/restaurar y eliminar sin perder la carpeta."""
import json
import pathlib
import sys

from playwright.sync_api import expect, sync_playwright

PORT, PROJ, OUT = sys.argv[1], pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
OUT.mkdir(parents=True, exist_ok=True)
PROJ.mkdir(parents=True, exist_ok=True)
(PROJ / "existente.txt").write_bytes(b"viejo\n")
KEY = "sk-ABCDEFGHIJKLMNOPQRSTUV123456"

with sync_playwright() as p:
    b = p.chromium.launch(args=["--disable-3d-apis"])      # sin GPU, el fondo animado (WebGL por software) deja la interfaz a 2-8 fps: se prueba con el fondo fijo
    pg = b.new_context(viewport={"width": 1400, "height": 900}).new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.set_default_timeout(9000)
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)
    fid = pg.evaluate("""async (path) => { const r = await fetch('/api/code/folders', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({path})}); const d = await r.json(); return d.id || d.folder.id }""", str(PROJ))
    pg.evaluate("(cfg) => localStorage.setItem('andromeda_code_cfg', JSON.stringify(cfg))", {"on": True, "folderId": fid, "profile": "", "permission": "accept_edits", "projectMcp": False})
    pg.reload(); pg.wait_for_selector("textarea", timeout=20000)
    pg.locator(".sb-mode button").nth(1).click()
    ta = pg.locator("textarea")
    expect(ta).to_be_enabled(timeout=15000)
    ta.click(); ta.type(f"[[aprobar]] cambia existente.txt con mi clave {KEY}"); pg.keyboard.press("Enter")
    for _ in range(80):
        if pg.get_by_test_id("install-suggest").count():
            pg.locator(".isg-pop .isg7-link").first.click()
        if (PROJ / "existente.txt").read_bytes() == b"nuevo\n":
            break
        pg.wait_for_timeout(250)
    assert (PROJ / "existente.txt").read_bytes() == b"nuevo\n", pg.locator("body").inner_text()[-1200:]
    pg.get_by_test_id("code-dock-toggle").click()                       # primero sale el resumen: Hilos, Contexto y paneles
    pg.get_by_test_id("code-launch-changes").click()
    expect(pg.locator(".code-cp").first).to_be_visible(timeout=20000)

    def convs():
        return pg.evaluate("() => JSON.parse(localStorage.getItem('andromeda_conversations') || '[]')")

    def menu(item, sub=None):
        pg.get_by_test_id("session-menu-btn").click()
        pg.get_by_role("menuitem", name=item).click()
        if sub:
            pg.get_by_role("menuitem", name=sub).click()

    # vista y estilo propios de la sesión
    menu("View", "Detailed")
    menu("Output style", "Concise")
    pg.wait_for_function("""() => JSON.parse(localStorage.getItem('andromeda_conversations') || '[]').some(c => c.view === 'detailed' && c.outputStyle === 'concise')""", timeout=6000)
    c = convs()[0]
    assert c["view"] == "detailed" and c["outputStyle"] == "concise"
    # bifurcar: no se puede sin elegir carpeta; la copia no lleva la clave
    menu("Fork…")
    go = pg.get_by_test_id("fork-go")
    expect(go).to_be_disabled()
    pg.get_by_test_id("fork-same").check()
    expect(go).to_be_enabled()
    go.click()
    pg.wait_for_function("() => JSON.parse(localStorage.getItem('andromeda_conversations')).length >= 2", timeout=10000)
    cs = convs()
    fork = next(x for x in cs if x.get("origin"))
    assert KEY not in json.dumps(fork["messages"]) and fork["code"]["folderId"] == fid
    assert fork["origin"]["conv"] != fork["id"] and any(KEY in json.dumps(x["messages"]) for x in cs if not x.get("origin"))
    pg.screenshot(path=str(OUT / "sesion.png"))
    # archivar → desaparece del historial y se puede restaurar
    menu("Archive")
    pg.wait_for_function("() => JSON.parse(localStorage.getItem('andromeda_conversations')).some(c => c.archived)", timeout=10000)
    pg.get_by_role("button", name="Archived").click()
    expect(pg.get_by_test_id("archived-row")).to_have_count(1)
    pg.get_by_test_id("unarchive").click()
    pg.wait_for_function("() => !JSON.parse(localStorage.getItem('andromeda_conversations')).some(c => c.archived)", timeout=10000)
    # eliminar: avisa de que la carpeta se conserva y la carpeta sigue ahí
    pg.get_by_text("↳").first.click() if pg.get_by_text("↳").count() else None
    menu("Delete")
    expect(pg.get_by_test_id("delete-note")).to_be_visible()
    pg.get_by_test_id("delete-go").click()
    assert (PROJ / "existente.txt").exists()
    assert not errs, errs
    b.close()
