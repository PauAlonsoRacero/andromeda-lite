"""Acciones del último mensaje: regenerar y editar y reenviar. Uso: python actions_flow.py <puerto> <workspace> <capturas>"""
import pathlib
import sys

from playwright.sync_api import expect, sync_playwright

PORT, WS, OUT = sys.argv[1], pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
(WS / "informe.md").write_text("# viejo\n", encoding="utf-8")
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1400, "height": 860})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)      # el arranque deja hecho el onboarding (harness.stack)
    from harness import enable_agent; enable_agent(pg)
    ta = pg.locator("textarea")
    ta.fill("Resume el contexto y guarda un informe")
    pg.keyboard.press("Enter")
    pg.get_by_test_id("approval-once").click(timeout=20000)
    expect(pg.get_by_text("Listo: he creado informe.md").first).to_be_visible(timeout=30000)
    pg.screenshot(path=str(OUT / "act-1.png"))

    # regenerar: vuelve a ejecutar la misma petición (otra aprobación) y no duplica el mensaje del usuario
    q = pg.get_by_text("Resume el contexto y guarda un informe", exact=True)
    antes = q.count()
    assert antes >= 1
    pg.get_by_role("button", name="Regenerate response").click()
    expect(pg.get_by_role("alertdialog")).to_be_visible(timeout=20000)
    assert q.count() == antes, f"el mensaje del usuario se duplicó ({antes} → {q.count()})"
    pg.get_by_test_id("approval-deny").click()
    expect(pg.get_by_role("alertdialog")).to_have_count(0, timeout=20000)

    # Origen de la respuesta: solo muestra lo que el mensaje guardó
    pg.get_by_role("button", name="Origin").last.click()
    origen = pg.get_by_role("term").filter(has_text="Tools").or_(pg.get_by_role("term").filter(has_text="Files")).first
    expect(origen).to_be_visible()
    pg.screenshot(path=str(OUT / "origin.png"))
    # editar y reenviar: devuelve el texto al cuadro y quita el intercambio
    expect(pg.get_by_role("button", name="Edit and resend")).to_be_visible(timeout=30000)
    pg.get_by_role("button", name="Edit and resend").click()
    assert ta.input_value() == "Resume el contexto y guarda un informe"
    assert q.count() == antes - 1, "el intercambio debía quitarse del chat"
    print("errs", errs)
    assert not errs, errs
