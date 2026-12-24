"""Contrato visual de las vistas que usan la misma API que la CLI."""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent / "e2e"))


@pytest.mark.e2e
def test_workspaces(tmp_path):
    from harness import stack
    from playwright.sync_api import expect, sync_playwright

    with stack(tmp_path, fake_ollama=True) as (port, _), sync_playwright() as pw:
        browser = pw.chromium.launch()
        p = browser.new_page(locale="es-ES", viewport={"width": 1440, "height": 880})
        errors = []
        p.on("pageerror", lambda e: errors.append(str(e)))
        p.set_default_timeout(7000)
        p.goto(f"http://127.0.0.1:{port}/")
        p.locator("textarea[data-composer]").wait_for()

        def go(tab):
            p.evaluate("t=>window.dispatchEvent(new CustomEvent('andromeda:go-tab',{detail:t}))", tab)

        def check(name, selector):
            item = p.locator(selector).first
            expect(item).to_be_visible()
            p.wait_for_timeout(350)
            box = item.bounding_box()
            assert box and box["width"] > 10 and box["x"] >= -1, (name, box)
            assert box["x"] + box["width"] <= p.viewport_size["width"] + 1, (name, box)
            assert p.evaluate("document.documentElement.scrollWidth <= innerWidth+1")
            if output := os.getenv("ANDROMEDA_UI_CAPTURES"):
                p.screenshot(path=str(Path(output) / (name + ".png")))
            assert not errors, errors

        p.locator(".sb-mode button").nth(1).click()
        toggle = p.get_by_test_id("code-dock-toggle")
        expect(toggle).to_have_attribute("aria-expanded", "false")
        toggle.click()
        p.wait_for_timeout(500)
        check("code", ".code-side")
        assert p.locator(".code-side").bounding_box()["x"] > p.locator(".code-main").bounding_box()["x"]
        toggle.click()
        expect(p.locator(".code-side")).to_have_count(0)
        p.locator(".sb-mode button").first.click()
        def sidebar():
            return p.locator("aside.sidebar-open").evaluate("""el => {
                const s = getComputedStyle(el)
                return [s.width, s.background, s.borderRadius, s.color]
            }""")

        go("customize")
        check("personalizar", ".cust-page")
        theme = sidebar()
        assert p.locator(".sidebar-toggle").evaluate("e => getComputedStyle(e).backgroundColor") == "rgba(0, 0, 0, 0)"
        go("projects")
        p.locator(".pj-head .primary").click()
        p.locator(".pj-create input").first.fill("Andromeda")
        p.locator(".pj-create textarea").fill("Organizar documentos y tareas con un asistente local.")
        p.locator(".pj-create .primary").click()
        check("proyecto", ".pj-side")
        assert p.locator(".pj-side").bounding_box()["x"] > p.locator(".pj-main").bounding_box()["x"]
        assert sidebar() == theme
        pinned = p.locator(".sb-group-label").filter(has_text="Andromeda")
        expect(pinned).to_have_count(0)
        p.locator(".pj-toolbar .pj-menu").click()
        p.get_by_test_id("pj-pin").click()
        expect(pinned).to_be_visible()
        p.locator(".pj-page .back").click()
        expect(p.locator(".pj-card .pj-pin")).to_have_attribute("aria-pressed", "true")
        check("proyectos", ".pj-card")
        p.locator(".pj-card .pj-pin").click()
        expect(pinned).to_have_count(0)
        p.locator(".sb-history-link").click()
        check("historial", ".thread-library .lib-tools input")
        go("artifacts")
        expect(p.locator(".art-create-grid")).to_be_visible()
        assert sidebar() == theme
        for kind in ("slides", "whiteboard", "design", "page", "docs", "sheet", "data"):
            p.get_by_test_id("create-" + kind).click()
            check(kind, ".ax-canvas")
            expect(p.locator(".env-controls [data-incognito-toggle]")).to_have_count(1)
            if kind == "sheet":
                if not p.locator(".ax-composer textarea").count():
                    p.get_by_test_id("env-ask").click()
                chip = p.get_by_test_id("art2-sel-chip")
                expect(chip).to_have_count(0)
                p.locator('[data-cell="A1"]').click()
                expect(chip).to_contain_text("A1")
                chip.locator("button").click()
                expect(chip).to_have_count(0)
            if kind == "design":
                p.locator(".ax-start > .ax-btn").click()
                logo = Path(__file__).parents[1] / "frontend/public/andromeda-logo.png"
                p.locator(".ax-canvas input[type=file]").first.set_input_files(str(logo))
                expect(p.locator(".ax-canvas svg image").first).to_be_attached()
            if kind == "whiteboard":
                toggle = p.locator(".env-controls [data-incognito-toggle]")
                toggle.click()
                p.get_by_test_id("env-ask").click()
                expect(p.locator(".ax-composer textarea")).to_be_disabled()
                toggle.click()
                draft = p.locator(".ax-composer textarea")
                expect(draft).to_be_enabled()
                jobs = "**/generate"
                p.route(jobs, lambda route: route.fulfill(status=409, json={"detail": "Otra tarea en marcha"}))
                draft.fill("Añade una nota")
                draft.press("Enter")
                expect(p.locator(".ax-composer-wrap [role=alert]")).to_contain_text("Otra tarea")
                expect(draft).to_have_value("Añade una nota")
                p.unroute(jobs)
            p.locator(".ax-back").click()
        expect(p.locator(".lib-entry")).to_have_count(7)
        check("biblioteca", ".art-create-grid")
        p.locator(".lib-heading .art2-search button").click()
        expect(p.locator(".lib-heading input")).to_be_visible()
        p.locator(".lib-heading input").fill("Pizarra")
        expect(p.locator(".lib-entry")).to_have_count(1)
        p.locator(".lib-entry").click()
        expect(p.locator(".wb-stage")).to_be_visible()
        p.set_viewport_size({"width": 960, "height": 690})
        check("pizarra-compacta", ".ax-top")
        p.locator(".ax-back").click()
        check("biblioteca-compacta", ".art-create-grid")
        p.set_viewport_size({"width": 1440, "height": 880})
        p.evaluate("window.dispatchEvent(new CustomEvent('andromeda:open-settings',{detail:'general'}))")
        check("preferencias", ".cfg-nav")
        # La detección del equipo no debe bloquear la selección de un modelo.
        held = []
        p.route("**/api/system/info", lambda route: held.append(route))
        levels = {k: {"candidates": [{"model": "local", "tier": 1}], "model": "local", "manual": True}
                  for k in ("low", "mid", "high", "ultra")}
        p.route("**/api/power/levels/generalist", lambda route: route.fulfill(json={"levels": levels}))
        p.locator('[data-section="models"]').click()
        selects = p.locator(".llm-level select")
        expect(selects).to_have_count(4)
        expect(selects.first).to_be_enabled()
        expect(selects.first).to_have_value("local")
        check("llm", ".llm-level")
        assert len(set(selects.evaluate_all("els => els.map(e => e.offsetWidth)"))) == 1
        assert held
        for request in held:
            request.continue_()
        p.locator(".cfg-search input").fill("sonido")
        p.locator('.cfg-nav [data-section="voice"]').click()
        expect(p.locator('[data-merged="sounds"]')).to_be_attached()
        assert not errors
        browser.close()


@pytest.mark.e2e
def test_project_menu_follows_trigger(tmp_path):
    from harness import stack
    from playwright.sync_api import expect, sync_playwright

    with stack(tmp_path, fake_ollama=True) as (port, _), sync_playwright() as pw:
        browser = pw.chromium.launch()
        p = browser.new_page(locale="es-ES", viewport={"width": 1366, "height": 820})
        p.goto(f"http://127.0.0.1:{port}/")
        p.locator("textarea[data-composer]").wait_for()
        p.locator(".sb-nav").filter(has_text="Proyectos").click()
        for name in ["Zeta", "Árbol", "Mar"]:
            p.locator(".pj-head .primary").click()
            p.locator(".pj-create input").first.fill(name)
            p.locator(".pj-create .primary").click()
            p.locator(".pj-page .back").click()
        p.locator(".pj-sort-menu").click()
        expect(p.get_by_role("menuitemradio").first).to_be_focused()
        p.keyboard.press("End")
        p.keyboard.press("ArrowUp")
        p.keyboard.press("Enter")
        expect(p.locator(".pj-card-name")).to_have_text(["Árbol", "Mar", "Zeta"])
        p.locator(".pj-direction").click()
        expect(p.locator(".pj-card-name").first).to_have_text("Zeta")
        p.locator(".pj-head .expand-search button").first.click()
        expect(p.locator(".pj-head .expand-search input")).to_be_focused()
        p.locator(".pj-head .expand-search input").fill("arbol")
        expect(p.locator(".pj-card-name")).to_have_text(["Árbol"])
        trigger = p.locator(".pj-card-more")
        trigger.click()
        expect(p.locator(".ctxm")).to_be_visible()
        p.set_viewport_size({"width": 960, "height": 650})
        p.wait_for_function("""() => {
            const menu = document.querySelector('.ctxm').getBoundingClientRect()
            const anchor = document.querySelector('.pj-card-more').getBoundingClientRect()
            return menu.left >= 0 && menu.right <= innerWidth && menu.bottom <= innerHeight
                && Math.abs(menu.right - anchor.right) < 3
        }""", timeout=3500)
        p.keyboard.press("Escape")
        expect(trigger).to_be_focused()
        # con el ratón de vuelta sobre el botón, su etiqueta no debe salir: se quedaba ella el Escape y el menú seguía abierto
        for _ in range(3):
            trigger.click()
            expect(p.locator(".ctxm")).to_be_visible()
            p.mouse.move(5, 5)
            p.wait_for_timeout(200)
            trigger.hover()
            p.wait_for_timeout(800)
            expect(p.locator(".and-tooltip")).to_have_count(0)
            p.keyboard.press("Escape")
            expect(trigger).to_be_focused()
        trigger.click()
        p.locator(".ctxm-it").filter(has_text="Fijar").click()
        expect(p.locator(".sb-group-label").filter(has_text="Árbol")).to_be_visible()
        browser.close()
