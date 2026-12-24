"""1.2 en Chromium: cada entorno abre vacío con cuatro muestras, hay UNA barra y UNA caja para escribir, y lo que se pide aparece en el lienzo."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent / "e2e"))
from fake_compat import motor as _motor  # noqa: E402
from test_gen_entornos_22dic import CREAR, PLAN  # noqa: E402

SE_VE = {"docs": "Resumen del informe anual", "slides": "Una historia", "sheet": "Alquiler", "whiteboard": "Pide", "design": "14 de mayo", "page": ""}


@pytest.mark.e2e
def test_pedir_en_la_barra_crea_en_el_lienzo(tmp_path, monkeypatch):
    from harness import stack
    from playwright.sync_api import expect, sync_playwright
    with _motor() as m:
        monkeypatch.setenv("ANDROMEDA_PROVIDERS_CONFIG", str(m.config(tmp_path / "providers.yaml")))
        monkeypatch.setenv("ANDROMEDA_OLLAMA_BASE_URL", "http://127.0.0.1:9")
        with stack(tmp_path) as (port, _), sync_playwright() as pw:
            b = pw.chromium.launch()
            p = b.new_page(viewport={"width": 1366, "height": 860}, locale="es-ES")
            p.set_default_timeout(12000)
            errores, agente = [], []
            p.on("pageerror", lambda e: errores.append(str(e)))
            p.on("request", lambda r: agente.append(r.url) if r.url.endswith("/api/agent/jobs") else None)
            p.goto(f"http://127.0.0.1:{port}/")
            p.locator("textarea[data-composer]").wait_for()
            p.evaluate("window.dispatchEvent(new CustomEvent('andromeda:go-tab',{detail:'artifacts'}))")
            for kind, (ask, buena, _bien) in CREAR.items():
                p.get_by_test_id("create-" + kind).click()
                expect(p.locator(".ax-shell")).to_have_attribute("data-type", kind)
                expect(p.locator(".ax-sample")).to_have_count(4)                              # vacío: solo muestras
                expect(p.locator(".ax-bar")).to_have_count(1)
                p.get_by_test_id("env-ask").click()
                caja = p.locator(".ax-composer textarea")
                expect(caja).to_have_count(1)                                                 # nunca dos cajas a la vez
                expect(caja).to_be_focused()
                m.cola += [PLAN, buena] if kind != "docs" else [buena]                        # el primer intento devuelve un plan en texto
                caja.fill(ask)
                caja.press("Enter")
                expect(p.get_by_test_id("env-result")).to_be_visible(timeout=20000)
                expect(p.locator(".ax-sample")).to_have_count(0)
                if kind == "page":
                    expect(p.frame_locator(".page-preview iframe").locator("h1")).to_have_text("Panadería Sol")
                elif kind == "slides":
                    p.locator(".sl-stage .sl-zone[data-field=subtitle]").click()             # la diapositiva es el dibujo del archivo; se escribe encima
                    expect(p.locator(".sl-stage .sl-write textarea")).to_have_value(SE_VE[kind])
                    p.keyboard.press("Escape")
                else:
                    expect(p.locator(".ax-canvas")).to_contain_text(SE_VE[kind])
                p.get_by_test_id("env-result").locator(".ax-btn").click()                     # Deshacer en la misma tarjeta
                expect(p.locator(".ax-sample")).to_have_count(4)
                caja.press("Escape")
                expect(p.locator(".ax-askbox")).to_have_count(0)
                p.locator(".ax-back").click()
            assert not errores and not agente
            b.close()


@pytest.mark.e2e
def test_muestras_y_formato_de_la_hoja(tmp_path):
    from harness import stack
    from playwright.sync_api import expect, sync_playwright
    with stack(tmp_path) as (port, _), sync_playwright() as pw:
        b = pw.chromium.launch()
        p = b.new_page(viewport={"width": 1100, "height": 760}, locale="es-ES")
        p.set_default_timeout(12000)
        errores = []
        p.on("pageerror", lambda e: errores.append(str(e)))
        p.goto(f"http://127.0.0.1:{port}/")
        p.locator("textarea[data-composer]").wait_for()
        p.evaluate("window.dispatchEvent(new CustomEvent('andromeda:go-tab',{detail:'artifacts'}))")
        for kind in ("docs", "slides", "sheet", "data", "design", "whiteboard", "page"):
            p.get_by_test_id("create-" + kind).click()
            p.locator(".ax-sample").nth(1).click()
            expect(p.locator(".ax-shell.is-empty")).to_have_count(0)
            expect(p.locator(".ax-sample")).to_have_count(0)
            if kind == "data":
                expect(p.locator(".dash-stat b").first).not_to_have_text("—")                 # los gráficos se calculan solos
            if kind == "sheet":
                p.locator('[data-cell="A2"]').click()
                p.locator(".ax-bar [data-tool=bold]").click()
                expect(p.locator('[data-cell="A2"]')).to_have_css("font-weight", "600")
                p.locator(".ax-bar [data-tool=bold]").click()
                expect(p.locator('[data-cell="A2"]')).not_to_have_css("font-weight", "600")
            fuera = p.evaluate("""() => { const m = document.querySelector('.ax-main').getBoundingClientRect(), b = document.querySelector('.ax-bar').getBoundingClientRect()
                return b.left < m.left - 1 || b.right > m.right + 1 || b.bottom > m.bottom }""")
            assert not fuera, kind
            p.locator(".ax-back").click()
        assert not errores
        b.close()
