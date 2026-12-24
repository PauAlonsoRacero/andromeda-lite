"""UI-05: flujo de Proyectos. Uso: python projects_flow.py <puerto> <capturas>"""
import pathlib
import re
import sys

from playwright.sync_api import expect, sync_playwright

PORT, OUT = sys.argv[1], pathlib.Path(sys.argv[2])
OUT.mkdir(parents=True, exist_ok=True)

with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_context(viewport={"width": 1400, "height": 900}).new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea, .code-side", timeout=20000)
    pg.get_by_role("button", name="Projects").first.click()
    expect(pg.locator(".mac-empty")).to_be_visible(timeout=10000)                # sin proyectos: vacío con explicación
    pg.screenshot(path=str(OUT / "proyectos-vacio.png"))
    pg.locator(".pj-head").get_by_role("button", name="New project").click()
    pg.get_by_label("Project name").fill("Demo UI05")
    pg.keyboard.press("Enter")
    # proyecto nuevo: cabecera con resumen en cero y se empieza por instrucciones (fila sugerida y abierta)
    expect(pg.locator(".pj-title")).to_have_text("Demo UI05", timeout=10000)
    expect(pg.locator(".pj-summary")).to_contain_text("No instructions")
    expect(pg.locator(".pj-summary")).to_contain_text("No memory")
    assert pg.locator('[data-section=instr]').get_attribute("data-state") == "empty"
    instr = pg.locator('[data-section=instr] .pj-row-h')
    if instr.get_attribute("aria-expanded") == "false":
        instr.click()
    expect(pg.locator('[data-section=instr] .pj-empty-act')).to_be_visible()
    expect(pg.locator('.pj-main .mac-empty, .pj-main .pj-empty').first).to_be_visible()   # conversaciones vacías con pista
    # ejecuciones: sin chats lanzados, o la sección no aparece o muestra su vacío útil (nunca error)
    assert pg.locator('[data-section=runs] .pj-empty').count() in (0, 1)
    # escribir instrucciones: el resumen y el estado cambian, y sobreviven a una recarga (no se pierde nada)
    ta = pg.locator('[data-section=instr] textarea')
    ta.click(); ta.fill("Responde siempre en español."); pg.locator(".pj-title").click()
    expect(pg.locator(".pj-summary")).to_contain_text("Has instructions", timeout=10000)
    assert pg.locator('[data-section=instr]').get_attribute("data-state") == "set"
    # memoria: escribir y comprobar que el resumen lo refleja
    pg.locator('[data-section=mem] .pj-row-h').click()
    expect(pg.locator('[data-section=mem] .pj-empty-act')).to_be_visible()
    pg.locator('[data-section=mem] textarea').fill("El cliente prefiere respuestas cortas.")
    pg.locator(".pj-title").click()
    expect(pg.locator(".pj-summary")).to_contain_text("Has memory", timeout=10000)
    # archivos: subir uno y ver contador y vacío desaparecer
    pg.locator('[data-section=ctx] .pj-row-h').click()
    expect(pg.locator('[data-section=ctx]')).to_contain_text("Add documents or a folder")
    pg.locator('[data-section=ctx] input[type=file]').first.set_input_files({"name": "nota.txt", "mimeType": "text/plain", "buffer": b"hola"})
    expect(pg.locator(".pj-file")).to_have_count(1, timeout=10000)
    expect(pg.locator(".pj-summary")).to_contain_text(re.compile(r"1 file\b"))
    pg.screenshot(path=str(OUT / "proyecto-detalle.png"))
    pg.reload(); pg.wait_for_selector("textarea, .code-side", timeout=20000)
    pg.get_by_role("button", name="Projects").first.click()
    pg.locator(".pj-card").first.click()
    expect(pg.locator(".pj-summary")).to_contain_text("Has instructions", timeout=10000)
    expect(pg.locator(".pj-summary")).to_contain_text("Has memory", timeout=10000)
    expect(pg.locator(".pj-summary")).to_contain_text(re.compile(r"1 file\b"), timeout=10000)
    # estrecho: el inspector pasa debajo y no hay desbordamiento horizontal
    pg.set_viewport_size({"width": 700, "height": 900})
    assert pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    pg.screenshot(path=str(OUT / "proyecto-estrecho.png"))
    assert not errs, errs
    b.close()
