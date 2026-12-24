"""Canvas: editar un archivo del workspace en el panel de vista previa, guardarlo y pedir un cambio a la IA.
Uso: python canvas_flow.py <puerto> <carpeta_workspace> <carpeta_capturas>"""
import pathlib
import sys

from playwright.sync_api import expect, sync_playwright

PORT, WS, OUT = sys.argv[1], pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1400, "height": 860})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_timeout(1200)
    pg.evaluate("""async () => { const t = (await (await fetch('/')).text()).match(/andromeda-session-token[^>]*content="([^"]+)"/);
      const h = {'Content-Type': 'application/json'}; if (t) h['X-Andromeda-Token'] = t[1];
      await fetch('/api/uistate/onboarding_done', {method: 'PUT', headers: h, body: JSON.stringify({value: 'true'})});
      await fetch('/api/files/write', {method: 'POST', headers: h, body: JSON.stringify({path: 'nota.md', content: '# Nota\\n\\nprimera versión\\n'})}) }""")
    pg.reload()
    pg.wait_for_timeout(1500)
    pg.get_by_role("button", name="Library").first.click()
    pg.get_by_text("nota.md").first.click()
    panel = pg.locator(".preview-panel")
    panel.wait_for(timeout=8000)
    panel.get_by_role("button", name="Edit").click()
    ed = panel.locator("textarea.canvas-editor")
    assert "primera versión" in ed.input_value()
    # Guardar está desactivado hasta que haya cambios
    assert panel.get_by_role("button", name="Save", exact=True).is_disabled()
    ed.fill("# Nota\n\nsegunda versión\n")
    panel.get_by_role("button", name="Save", exact=True).click()
    pg.locator(".notice13").wait_for(timeout=5000)
    assert "Saved" in pg.locator(".notice13").inner_text()
    assert (WS / "nota.md").read_text(encoding="utf-8") == "# Nota\n\nsegunda versión\n"
    pg.screenshot(path=str(OUT / "canvas-1.png"))
    # Ctrl+S también guarda
    ed.fill("# Nota\n\ntercera versión\n")
    ed.press("Control+s")
    pg.wait_for_timeout(800)
    assert (WS / "nota.md").read_text(encoding="utf-8") == "# Nota\n\ntercera versión\n"
    # cerrar con cambios sin guardar pregunta; «Keep editing» no pierde nada y «Discard» no toca el archivo
    ed.fill("# Nota\n\ncambio sin guardar\n")
    panel.get_by_role("button", name="Close").click()
    panel.get_by_role("alertdialog").wait_for(timeout=3000)
    panel.get_by_role("button", name="Keep editing").click()
    assert ed.input_value() == "# Nota\n\ncambio sin guardar\n"
    panel.get_by_role("button", name="Close").click()
    panel.get_by_role("alertdialog").get_by_role("button", name="Discard").click()
    pg.wait_for_timeout(600)
    assert pg.locator(".preview-panel").count() == 0
    assert (WS / "nota.md").read_text(encoding="utf-8") == "# Nota\n\ntercera versión\n"
    # Una propuesta cambia solo el borrador hasta que se guarda explícitamente.
    pg.route("**/api/improve/file", lambda r: r.fulfill(json={"draft": r.request.post_data_json["draft"]+"Conclusión."}))
    pg.get_by_text("nota.md").first.click()
    panel = pg.locator(".preview-panel")
    panel.get_by_role("button", name="Edit").click()
    panel.locator("textarea.canvas-editor").fill("# Nota\n\ncuarta versión\n")
    panel.get_by_placeholder("Ask the AI for a change to this file…").fill("añade una conclusión")
    panel.get_by_role("button", name="Ask", exact=True).click()
    draft = panel.locator("textarea.canvas-editor")
    expect(draft).to_have_value("# Nota\n\ncuarta versión\nConclusión.")
    assert (WS / "nota.md").read_text(encoding="utf-8") == "# Nota\n\ntercera versión\n"
    panel.get_by_role("button", name="Save", exact=True).click()
    expect(panel.get_by_role("button", name="Save", exact=True)).to_be_disabled()
    assert (WS / "nota.md").read_text(encoding="utf-8") == draft.input_value()
    print("errs", errs)
    assert not errs, errs
