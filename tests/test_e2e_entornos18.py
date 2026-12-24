"""Entorno de diapositivas en Chromium con el modelo simulado y el almacén real."""
import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).parent / "e2e"))


@pytest.mark.e2e
def test_presentacion_en_su_entorno(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright, expect
    with stack(tmp_path, fake_ollama=True) as (port, _), sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1360, "height": 840})
        jobs, errors = [], []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("request", lambda r: jobs.append(r.post_data_json) if r.url.endswith("/generate") and r.method == "POST" else None)
        page.set_default_timeout(10000)
        page.goto(f"http://127.0.0.1:{port}/")
        page.locator("textarea[data-composer]").fill("borrador principal")
        page.get_by_test_id("improve-draft").click()
        expect(page.locator("textarea[data-composer]")).to_have_value("Propuesta independiente", timeout=12000)
        assert not jobs
        page.evaluate("window.dispatchEvent(new CustomEvent('andromeda:go-tab',{detail:'artifacts'}))")
        page.get_by_test_id("create-slides").click()
        ask = page.locator(".ax-chat textarea").last
        ask.fill("Crea una presentación sobre Marte [[slides18]]")
        ask.press("Enter")
        try:
            expect(page.locator(".ax-canvas")).to_contain_text("Prueba de Marte", timeout=12000)
        finally:
            print(errors, page.locator("body").inner_text()[-1100:])
        assert len(jobs) == 1 and "borrador principal" not in str(jobs)
        page.locator(".ax-back").click()
        for kind in ["docs", "sheet", "whiteboard", "design", "data", "page"]:
            page.get_by_test_id("create-" + kind).click()
            expect(page.locator(".ax-shell")).to_have_attribute("data-type", kind)
            if not ask.is_visible():
                page.locator("[data-tool=chat]").click()
            expect(ask).to_be_visible()
            expect(page.locator(".art2-msg")).to_have_count(0)
            expect(page.get_by_test_id("fix-with-ai")).to_have_count(0)
            page.locator(".ax-back").click()
        assert not errors
        browser.close()


@pytest.mark.e2e
def test_tareas_separadas(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright, expect
    with stack(tmp_path, fake_ollama=True) as (port, _), sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1100, "height": 780})
        page.set_default_timeout(7000)
        page.goto(f"http://127.0.0.1:{port}/")
        page.locator("textarea[data-composer]").wait_for()
        page.evaluate("window.dispatchEvent(new CustomEvent('andromeda:go-tab',{detail:'projects'}))")
        page.locator(".pj-head .primary").click()
        page.locator(".pj-create input").first.fill("Proyecto aislado")
        page.locator(".pj-create .primary").click()
        page.locator(".pj-compose textarea").fill("Revisar el texto\nPreparar el gráfico")
        page.get_by_test_id("split-tasks").click()
        expect(page.locator(".pj-recents .pj-rec")).to_have_count(2)
        page.locator(".pj-recents .pj-rec").filter(has_text="Preparar el gráfico").click()
        expect(page.locator("textarea[data-composer]")).to_have_value("Preparar el gráfico")
        browser.close()
