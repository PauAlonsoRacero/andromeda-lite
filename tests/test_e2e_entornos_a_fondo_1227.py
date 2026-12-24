"""1.2 en Chromium: se ve construir por partes, llega el sello de la revisión, lo marcado ofrece acciones y un gráfico se ata a una hoja."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent / "e2e"))
from fake_compat import motor as _motor  # noqa: E402
from test_entornos_a_fondo_1227 import Modelo  # noqa: E402

TEMA = {"system": "ocean_brief", "primary": "#123F6D", "background": "#FBFCFE", "text": "#10243A", "accent": "#C0392B", "surface": "#E9F0F7", "muted": "#425F7C", "font_heading": "Helvetica", "font_body": "Helvetica"}
FOTOS = os.environ.get("ANDROMEDA_E2E_FOTOS")


def _foto(p, nombre):
    if FOTOS:
        p.screenshot(path=f"{FOTOS}/{nombre}.png")


@pytest.mark.e2e
def test_construir_por_partes_revisar_y_retocar(tmp_path, monkeypatch):
    from harness import stack
    from playwright.sync_api import expect, sync_playwright
    modelo = Modelo()

    def plan(cuerpo):
        rf = (cuerpo.get("response_format") or {}).get("json_schema") or {}
        time.sleep(0.6)
        return {"content": asyncio.run(modelo(cuerpo["messages"], 1000, fmt=rf.get("schema")))["text"]}
    with _motor() as m:
        m.plan = plan
        monkeypatch.setenv("ANDROMEDA_PROVIDERS_CONFIG", str(m.config(tmp_path / "providers.yaml")))
        monkeypatch.setenv("ANDROMEDA_OLLAMA_BASE_URL", "http://127.0.0.1:9")
        with stack(tmp_path) as (port, _), sync_playwright() as pw:
            b = pw.chromium.launch()
            p = b.new_page(viewport={"width": 1366, "height": 860}, locale="es-ES", device_scale_factor=2 if FOTOS else 1)
            p.set_default_timeout(15000)
            errores = []
            p.on("pageerror", lambda e: errores.append(str(e)))
            p.goto(f"http://127.0.0.1:{port}/")
            p.locator("textarea[data-composer]").wait_for()
            p.evaluate("window.dispatchEvent(new CustomEvent('andromeda:go-tab',{detail:'artifacts'}))")
            for kind, pide in (("slides", "Presentación para el comité sobre poner placas solares"), ("docs", "Informe sobre poner placas solares en la nave")):
                p.get_by_test_id("create-" + kind).click()
                p.get_by_test_id("env-ask").click()
                caja = p.locator(".ax-composer textarea")
                caja.fill(pide)
                caja.press("Enter")
                expect(p.locator(".lp")).to_be_visible(timeout=20000)                         # vista previa mientras se construye
                expect(p.locator('.lp img, .lp-sec').nth(1)).to_be_visible(timeout=20000)
                p.wait_for_timeout(700)
                _foto(p, kind + "-vivo")
                expect(p.get_by_test_id("env-result")).to_be_visible(timeout=60000)
                expect(p.locator(".lp")).to_have_count(0)
                expect(p.get_by_test_id("env-result")).to_contain_text("Revisad")             # el sello
                _foto(p, kind + "-hecho")
                if kind == "slides":
                    p.locator(".sl-stage .sl-zone[data-field=title]").first.click()
                    expect(p.get_by_test_id("quick-exec")).to_be_visible()
                    _foto(p, "slides-seleccion")
                    p.keyboard.press("Escape")
                caja.press("Escape")
                p.locator(".ax-back").click()
            assert not errores
            b.close()


@pytest.mark.e2e
def test_un_grafico_se_ata_a_una_hoja_desde_su_diapositiva(tmp_path):
    from harness import stack
    from playwright.sync_api import expect, sync_playwright
    crea = """async ([tipo, titulo, content]) => (await (await fetch('/api/art', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ type: tipo, title: titulo, content }) })).json())"""
    with stack(tmp_path) as (port, _), sync_playwright() as pw:
        b = pw.chromium.launch()
        p = b.new_page(viewport={"width": 1366, "height": 860}, locale="es-ES", device_scale_factor=2 if FOTOS else 1)
        p.set_default_timeout(12000)
        errores = []
        p.on("pageerror", lambda e: errores.append(str(e)))
        p.goto(f"http://127.0.0.1:{port}/")
        p.locator("textarea[data-composer]").wait_for()
        h = p.evaluate(crea, ["sheet", "Ventas", {"version": 2, "active": 0, "sheets": [{"name": "Datos", "columns": 2, "rows": [["Mes", "Ventas"], ["Enero", 1000], ["Febrero", 1500]]}]}])
        s = p.evaluate(crea, ["slides", "Ventas del año", {"title": "Ventas", "theme": TEMA, "slides": [{"layout": "chart", "title": "Febrero sube", "chart": {"kind": "bar", "categories": ["x"], "series": [{"name": "y", "values": [1]}]}}]}])
        assert h.get("id") and s.get("id"), json.dumps([h, s])[:400]
        p.evaluate("window.dispatchEvent(new CustomEvent('andromeda:go-tab',{detail:'artifacts'}))")
        p.get_by_text("Ventas del año").first.click()
        lista = p.get_by_test_id("slide-link")
        lista.wait_for()
        lista.select_option(index=1)
        expect(lista).not_to_have_value("")
        p.wait_for_timeout(500)
        assert "1500" in p.evaluate("async (id) => JSON.stringify(await (await fetch('/api/art/' + id)).json())", s["id"])
        _foto(p, "slides-atada")
        assert not errores
        b.close()
