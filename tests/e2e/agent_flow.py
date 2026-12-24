"""Recorrido de interfaz (F59): modo agente con plan, aprobación de escritura y panel de progreso.

Requiere: backend en :8123 con ANDROMEDA_OLLAMA_BASE_URL apuntando a tests/e2e/fake_ollama.py y el frontend compilado.
Uso: python tests/e2e/agent_flow.py <carpeta_workspace> <carpeta_capturas> [puerto_backend]
"""
import pathlib
import sys

from playwright.sync_api import expect, sync_playwright

WS, OUT = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
PORT = sys.argv[3] if len(sys.argv) > 3 else "8123"
(WS / "informe.md").write_text("# viejo\n", encoding="utf-8")   # existente: sobrescribir exige aprobación
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1400, "height": 860})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_timeout(1500)
    # Primer arranque: el asistente exige un modelo del catálogo; el de prueba no lo es, así que se marca como hecho.
    pg.evaluate("""async () => { const t = (await (await fetch('/')).text()).match(/andromeda-token[^>]*content="([^"]+)"/); 
      const h = {'Content-Type': 'application/json'}; if (t) h['X-Andromeda-Token'] = t[1];
      await fetch('/api/uistate/onboarding_done', {method: 'PUT', headers: h, body: JSON.stringify({value: 'true'})}) }""")
    pg.reload()
    pg.wait_for_timeout(2500)
    from harness import enable_agent; enable_agent(pg)
    pg.locator("textarea").fill("Escribe el archivo informe.md con un resumen de prueba")
    pg.keyboard.press("Enter")
    # aprobación en línea con la acción literal
    expect(pg.get_by_role("alertdialog")).to_be_visible(timeout=20000)
    pg.screenshot(path=str(OUT / "1-aprobacion.png"))
    assert (WS / "informe.md").read_text(encoding="utf-8") == "# viejo\n", "se escribió ANTES de aprobar"
    pg.get_by_test_id("approval-once").click()
    expect(pg.get_by_text("Listo: he creado informe.md")).to_be_visible(timeout=20000)
    assert (WS / "informe.md").read_text(encoding="utf-8").startswith("# Informe")
    # botón del panel bajo «Sistema» con el progreso
    trig = pg.locator("button.sp-trigger")
    trig.click()
    pg.wait_for_timeout(700)
    pg.screenshot(path=str(OUT / "2-panel.png"))
    card = pg.locator(".sp-island")
    expect(card).to_contain_text("informe.md")
    expect(card).to_contain_text("Revisar")
    box_t, box_s = trig.bounding_box(), pg.locator(".sm-ind-btn").bounding_box()
    assert box_t["y"] > box_s["y"] + box_s["height"] - 2, "el botón debe quedar bajo «Sistema»"
    if pg.locator("#and-tooltip").is_visible():
        pg.keyboard.press("Escape")
        expect(pg.locator("#and-tooltip")).to_have_count(0)
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(700)
    assert pg.locator(".sp-island.open").count() == 0
    print("OK errores de página:", errs)
    b.close()
