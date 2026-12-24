"""Gráficos, cuestionarios y flashcards declarativos en la respuesta.
Uso: python blocks_flow.py <puerto> <carpeta_workspace> <carpeta_capturas>"""
import pathlib
import sys

from playwright.sync_api import sync_playwright

PORT, OUT = sys.argv[1], pathlib.Path(sys.argv[3])
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1400, "height": 1000})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)      # el arranque deja hecho el onboarding (harness.stack)
    pg.locator("textarea").fill("[[bloques]] dame de todo")
    pg.keyboard.press("Enter")
    pg.locator(".chart-block").first.wait_for(timeout=20000)

    # 1) gráfico de barras: 3 barras, título como TEXTO (sin <img> ni ejecución), tabla alternativa
    assert pg.locator(".chart-block svg rect.ch-fill").count() == 3
    titulo = pg.locator(".chart-title").inner_text()
    assert "Ventas" in titulo and "<img" in titulo, titulo
    assert pg.locator(".chart-block img").count() == 0
    assert pg.evaluate("window.__pwn") is None
    assert "Ventas" in pg.locator(".chart-block").get_attribute("aria-label")
    pg.locator(".chart-table summary").click()
    assert pg.locator(".chart-table td", has_text="150€").count() == 1
    pg.locator(".chart-block").first.screenshot(path=str(OUT / "chart-1.png"))
    # 2) el JSON inválido se ve como código, no desaparece
    assert pg.locator("code", has_text='"radar"').count() == 1
    # 3) cuestionario: corrección local
    pg.locator(".quiz-opt", has_text="Red").first.click()
    assert pg.locator(".quiz-feedback.bad").count() == 1 and "Es de transporte" in pg.locator(".quiz-feedback").first.inner_text()
    assert pg.locator(".quiz-opt.ok").count() == 1
    pg.locator(".quiz-opt", has_text="443").click()
    assert "You got 1 of 2 right" in pg.locator(".quiz-score").inner_text(), pg.locator(".quiz-score").inner_text()
    pg.locator(".quiz-score button").click()
    assert pg.locator(".quiz-opt:disabled").count() == 0
    # 4) flashcards
    pg.locator(".fc-card").click()
    assert "cloroplastos" in pg.locator(".fc-text").inner_text()
    pg.get_by_role("button", name="I knew it").click()
    assert "Glucosa" not in pg.locator(".fc-text").inner_text() and "produce" in pg.locator(".fc-text").inner_text()
    pg.screenshot(path=str(OUT / "blocks-1.png"))
    print("errs", errs)
    assert not errs, errs
