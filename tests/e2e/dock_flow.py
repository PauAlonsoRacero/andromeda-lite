"""PANE-01/02: panel lateral de Code (terminal, archivos y navegador). Uso: python dock_flow.py <puerto> <proyecto> <capturas>"""
import json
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
    fid = pg.evaluate("""async (path) => { const r = await fetch('/api/code/folders', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({path})}); const d = await r.json(); return d.id || d.folder.id }""", str(PROJ))
    pg.evaluate("(cfg) => localStorage.setItem('andromeda_code_cfg', JSON.stringify(cfg))", {"on": True, "folderId": fid, "profile": "", "permission": "ask", "projectMcp": False})
    pg.reload(); pg.wait_for_selector("textarea", timeout=20000)
    pg.locator(".sb-mode button").nth(1).click()
    panel = pg.get_by_test_id("code-panel")
    expect(panel).to_have_count(0)                                # plegado por defecto: ningún panel
    expect(pg.locator(".tb-tool")).to_have_count(0)               # un solo botón abre el lateral; sin iconos sueltos arriba

    def abrir(k):
        if pg.get_by_test_id("code-panel").count() == 0:
            pg.get_by_test_id("code-dock-toggle").click()
        if pg.get_by_test_id(f"code-launch-{k}").count() == 0:
            pg.get_by_test_id("code-panel-home").click()
        pg.get_by_test_id(f"code-launch-{k}").click()
    # atajos documentados en la paleta
    pg.keyboard.press("ControlOrMeta+k"); pg.get_by_role("dialog").get_by_role("combobox").fill("shortcuts"); pg.keyboard.press("Enter")
    expect(pg.locator(".pal-keys")).to_contain_text("Open or close the panels"); pg.keyboard.press("Escape")

    # el atajo abre y pliega el lateral de Code
    expect(pg.get_by_test_id("code-composer-bar")).to_contain_text(PROJ.name, timeout=10000)
    pg.wait_for_load_state("networkidle")                         # el atajo lo escucha Dock.jsx, que se carga aparte
    pg.locator("body").click(position={"x": 5, "y": 450})
    pg.keyboard.press("ControlOrMeta+`")
    expect(panel).to_be_visible(timeout=10000)
    pg.keyboard.press("ControlOrMeta+`")
    expect(panel).to_have_count(0, timeout=10000)

    # terminal viva, aislada o normal visible, y entrada real al PTY
    abrir("terminal")
    expect(pg.locator(".env-tab.on")).to_be_visible(timeout=15000)
    assert pg.locator(".env-chip").inner_text().strip() != ""
    pg.locator(".xterm").first.click()
    pg.keyboard.type("echo hola$((20+22))\n")
    expect(pg.locator(".xterm-rows")).to_contain_text("hola42", timeout=15000)
    pg.screenshot(path=str(OUT / "dock-derecha.png"))

    # recarga: la terminal se reanuda por id con su búfer
    pg.reload(); pg.wait_for_selector("textarea", timeout=20000)
    pg.locator(".sb-mode button").nth(1).click()
    expect(pg.get_by_test_id("code-composer-bar")).to_contain_text(PROJ.name, timeout=10000)
    abrir("terminal")
    expect(pg.locator(".xterm-rows")).to_contain_text("hola42", timeout=15000)

    # segunda terminal, renombrar y cerrar
    pg.get_by_role("button", name="New terminal").click()
    expect(pg.locator(".env-tab")).to_have_count(2, timeout=10000)
    expect(pg.locator(".term-view:not(.term-hidden) .xterm")).to_be_visible(timeout=10000)
    pg.wait_for_timeout(300)                                   # deja pasar el enfoque automático de la terminal recién creada
    pg.locator(".env-tab.on").dblclick()
    expect(pg.locator(".term-rename")).to_be_focused(timeout=3000)
    pg.keyboard.type("build"); pg.keyboard.press("Enter")
    expect(pg.locator(".env-tab.on")).to_contain_text("build", timeout=5000)
    assert pg.locator(".xterm").count() == 2           # renombrar no remonta ni duplica la terminal
    pg.locator(".env-tab.on .env-tab-x").click()
    aviso = pg.get_by_role("alertdialog")                       # con procesos dentro (el propio shell aislado) pide confirmación
    pg.wait_for_timeout(800)
    if aviso.count():
        aviso.get_by_role("button", name="Close", exact=True).click()
    expect(pg.locator(".env-tab")).to_have_count(1, timeout=10000)

    # ── Archivos (PANE-04): árbol perezoso, edición con guardado automático, conflicto y solo lectura ──
    (PROJ / "src").mkdir(exist_ok=True)
    (PROJ / "src" / "app.py").write_text("print('hola')\n", encoding="utf-8")
    (PROJ / ".env").write_text("TOKEN=secreto\n", encoding="utf-8")
    abrir("files")
    expect(pg.get_by_role("treeitem", name="src")).to_be_visible(timeout=10000)
    assert pg.get_by_role("treeitem", name="app.py").count() == 0           # perezoso: no se ha abierto src
    pg.get_by_role("treeitem", name="src").click()
    pg.get_by_role("treeitem", name="app.py").click()
    expect(pg.locator(".fp-code")).to_contain_text("print('hola')", timeout=10000)      # el código se ve coloreado; editar es un paso
    pg.get_by_test_id("code-panel").get_by_role("button", name="Edit", exact=True).click()
    expect(pg.locator(".fp-text")).to_have_value("print('hola')\n", timeout=10000)
    pg.locator(".fp-text").fill("print('adios')\n")
    expect(pg.locator(".save-ind")).to_have_attribute("data-save", "saved", timeout=8000)   # guardado automático
    assert (PROJ / "src" / "app.py").read_text(encoding="utf-8") == "print('adios')\n"
    # cambia por debajo (otro editor / el agente) y se edita sin recargar → conflicto, nada pisado
    (PROJ / "src" / "app.py").write_text("# cambiado fuera\n", encoding="utf-8")
    pg.locator(".fp-text").fill("print('mio')\n")
    expect(pg.locator(".save-ind")).to_have_attribute("data-save", "conflict", timeout=8000)
    assert (PROJ / "src" / "app.py").read_text(encoding="utf-8") == "# cambiado fuera\n"
    pg.get_by_role("button", name="Compare").click()
    expect(pg.locator(".save-diff")).to_be_visible()
    pg.get_by_role("button", name="Discard mine").click()
    expect(pg.locator(".fp-text")).to_have_value("# cambiado fuera\n")
    # sensible: se lee, no se escribe
    pg.get_by_role("treeitem", name=".env").click()
    expect(pg.locator(".fp-text")).to_have_attribute("readonly", "")
    # menú contextual
    pg.get_by_role("treeitem", name="app.py").click(button="right")
    expect(pg.get_by_role("menuitem", name="Copy path")).to_be_visible()
    pg.keyboard.press("Escape"); pg.locator(".fp-editor").click()
    # búsqueda dentro de los archivos
    pg.get_by_label("Inside files").check()
    pg.locator(".fp-panel input[type=search]").fill("cambiado")
    pg.locator(".fp-panel input[type=search]").press("Enter")
    expect(pg.locator(".fp-hit").first).to_contain_text("src/app.py", timeout=8000)
    pg.screenshot(path=str(OUT / "dock-archivos.png"))

    # ── Navegador (PANE-03 fase 1): bloqueo de red privada, aprobación local y visor aislado ──
    import http.server
    import socketserver
    import threading

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers()
            self.wfile.write(b"<html><body><h1 id=x>servidor-de-desarrollo</h1></body></html>")

        def log_message(self, *a):
            pass
    srv = socketserver.TCPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    dev = f"http://127.0.0.1:{srv.server_address[1]}/"
    abrir("preview")
    pg.locator(".env-url").fill("http://169.254.169.254/latest/meta-data/"); pg.locator(".env-url").press("Enter")
    expect(pg.locator(".br-panel .env-note.warn")).to_be_visible(timeout=8000)
    assert pg.get_by_role("button", name="Approve this local server").count() == 0          # metadatos de nube: nunca se ofrece aprobar
    pg.locator(".env-url").fill(dev); pg.locator(".env-url").press("Enter")
    pg.get_by_role("button", name="Approve this local server").click()
    expect(pg.locator(".br-frame")).to_be_visible(timeout=10000)
    sandbox = pg.locator(".br-frame").get_attribute("sandbox")
    assert "allow-same-origin" not in sandbox and "allow-scripts" in sandbox, sandbox        # no comparte origen con la app
    expect(pg.frame_locator(".br-frame").locator("#x")).to_have_text("servidor-de-desarrollo", timeout=10000)
    pg.locator(".env-url").fill(f"http://127.0.0.1:{PORT}/"); pg.locator(".env-url").press("Enter")   # Andromeda no se abre dentro de sí misma
    expect(pg.locator(".br-panel .env-note.warn")).to_be_visible(timeout=8000)
    pg.screenshot(path=str(OUT / "dock-navegador.png"))
    srv.shutdown()
    # fuera de Code no hay panel de Code, y el atajo no lo abre
    pg.locator(".sb-mode button").nth(0).click()
    expect(panel).to_have_count(0, timeout=10000)
    assert errs == [], errs
    b.close()
print("ok")
