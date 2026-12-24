"""Cuadro de escritura: pegado largo → adjunto, y cola de mensajes mientras el agente espera una aprobación.
Uso: python composer_flow.py <puerto> <carpeta_workspace> <carpeta_capturas>"""
import pathlib
import sys

from playwright.sync_api import expect, sync_playwright

PORT, WS, OUT = sys.argv[1], pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
(WS / "informe.md").write_text("# viejo\n", encoding="utf-8")      # existente: sobrescribir pide aprobación
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1400, "height": 860})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)      # el arranque deja hecho el onboarding (harness.stack)
    ta = pg.locator("textarea")

    # 1) pegado largo → adjunto (no llena el cuadro)
    pg.evaluate("""() => { const ta = document.querySelector('textarea'); ta.focus();
      const dt = new DataTransfer(); dt.setData('text/plain', 'línea de prueba\\n'.repeat(800));
      ta.dispatchEvent(new ClipboardEvent('paste', {clipboardData: dt, bubbles: true, cancelable: true})) }""")
    expect(pg.get_by_text("Pasted text").or_(pg.get_by_text("Texto pegado"))).to_be_visible()
    assert ta.input_value() == "", "el pegado largo no debería ir al cuadro"
    pg.screenshot(path=str(OUT / "comp-1-pegado.png"))
    # pegado corto: sigue yendo al cuadro
    pg.evaluate("""() => { const ta = document.querySelector('textarea');
      const dt = new DataTransfer(); dt.setData('text/plain', 'hola');
      ta.dispatchEvent(new ClipboardEvent('paste', {clipboardData: dt, bubbles: true, cancelable: true})) }""")
    pg.get_by_title("Remove").first.click() if pg.get_by_title("Remove").count() else None

    # 2) cola: el agente espera aprobación (está «respondiendo»); lo escrito se encola y sale al terminar
    from harness import enable_agent; enable_agent(pg)
    ta.fill("Resume el contexto y guarda un informe")
    pg.keyboard.press("Enter")
    expect(pg.get_by_role("alertdialog")).to_be_visible(timeout=20000)
    # Las entradas de hasta 8000 caracteres son aclaraciones del trabajo vivo.
    ta.fill("segundo mensaje en cola " + "detalle " * 1001)
    pg.keyboard.press("Enter")
    queue = pg.get_by_test_id("message-queue")
    queue.locator("xpath=ancestor::details[1]").locator(":scope > summary").click()
    expect(queue.get_by_text("segundo mensaje en cola")).to_be_visible()
    assert ta.input_value() == "", "el mensaje en cola debe vaciar el cuadro"
    pg.screenshot(path=str(OUT / "comp-2-cola.png"))
    pg.get_by_test_id("approval-once").click()
    # al terminar la primera respuesta, la cola sale sola: el segundo mensaje arranca otro trabajo del agente y pide aprobación
    expect(pg.get_by_text("Listo: he creado informe.md").first).to_be_visible(timeout=30000)
    expect(pg.get_by_role("alertdialog")).to_be_visible(timeout=30000)
    expect(pg.get_by_text("Queued 1")).to_have_count(0)
    expect(pg.get_by_text("segundo mensaje en cola").first).to_be_visible()      # ya como mensaje del usuario
    pg.screenshot(path=str(OUT / "comp-3-cola-enviada.png"))
    print("errs", errs)
    assert not errs, errs
