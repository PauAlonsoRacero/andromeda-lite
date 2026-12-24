"""ECO-06: asistente de importación en Chromium real. Uso: python import_flow.py <puerto> <carpeta-origen> <capturas>"""
import pathlib
import sys

from playwright.sync_api import expect, sync_playwright

PORT, ORIGEN, OUT = sys.argv[1], sys.argv[2], pathlib.Path(sys.argv[3])
OUT.mkdir(parents=True, exist_ok=True)

with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_context(viewport={"width": 1400, "height": 900}).new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)
    dlg = pg.locator(".imp-sheet")

    # 1) acceso desde Personalizar → Skills (UX-005: ya no está en el chat); cancelable en el paso 1
    pg.get_by_role("button", name="Mods").first.click()
    pg.get_by_role("tab", name="Skills").click()
    pg.get_by_test_id("open-import-wizard").click()
    expect(dlg).to_be_visible(timeout=10000)
    dlg.locator(".sheet-actions button").first.click()                                                  # Cancelar
    expect(dlg).to_have_count(0)

    # 2) acceso desde la paleta de comandos; cancelable en el paso 2 (revisión)
    pg.keyboard.press("ControlOrMeta+k")
    pg.keyboard.type("import from another")
    expect(pg.locator("#pal-import")).to_be_visible(timeout=10000)                                      # la acción está en la paleta
    pg.locator("#pal-import").click()
    expect(dlg).to_be_visible(timeout=10000)
    pg.wait_for_timeout(700)                                                                            # la paleta termina de cerrarse
    pg.locator(".imp-path input").fill(ORIGEN)
    pg.locator(".imp-path button").click()
    expect(pg.locator(".imp-table")).to_be_visible(timeout=15000)
    rows = pg.locator(".imp-table tbody tr")
    assert rows.count() >= 8, rows.count()
    assert pg.locator(".imp-badge.st-quarantine").count() >= 1 and pg.locator(".imp-off").count() == 1   # lo desactivado se muestra siempre
    assert "sk-secreto-123" not in pg.content()                                                         # los valores de entorno no llegan a la pantalla
    pg.screenshot(path=str(OUT / "importar-revision.png"))
    dlg.locator(".sheet-actions button").first.click()                                                  # Cancelar
    expect(dlg).to_have_count(0)
    assert pg.evaluate("fetch('/api/imports').then(r=>r.json())")["imports"] == []                     # cancelar no deja rastro

    # 3) flujo completo: revisar → continuar → confirmar (activando skills) → informe
    pg.get_by_test_id("open-import-wizard").click()
    pg.locator(".imp-path input").fill(ORIGEN)
    pg.locator(".imp-path button").click()
    expect(pg.locator(".imp-table")).to_be_visible(timeout=15000)
    dlg.locator(".sheet-actions .btn-primary").click()                                                  # Continuar
    expect(pg.locator(".imp-check input")).to_be_visible()
    assert pg.locator(".imp-check input").is_checked() is False                                         # nada se activa por defecto
    pg.locator(".imp-check input").check()
    pg.locator(".sheet-actions .btn-primary").click()
    expect(pg.locator(".sheet-card[role=status]")).to_be_visible(timeout=20000)
    imps = pg.evaluate("fetch('/api/imports').then(r=>r.json())")["imports"]
    assert len(imps) == 1 and imps[0]["activated"] is True
    plug = [x for x in pg.evaluate("fetch('/api/plugins').then(r=>r.json())")["plugins"] if x["id"] == imps[0]["plugin_id"]]
    assert plug and "resumen-notas" in plug[0]["skills"]
    assert pg.evaluate("fetch('/api/imports/sessions').then(r=>r.json())")["sessions"][0]["readonly"] is True
    pg.screenshot(path=str(OUT / "importar-informe.png"))

    # 4) deshacer desde el informe
    dlg.locator(".sheet-actions .btn-glass").first.click()
    pg.wait_for_function("fetch('/api/imports').then(r=>r.json()).then(j=>j.imports.length===0)", timeout=10000)
    pg.locator(".sheet-actions .btn-primary").click()
    expect(dlg).to_have_count(0)
    assert not errs, errs
    b.close()
