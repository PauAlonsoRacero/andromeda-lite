"""E16 en el navegador: activar, preguntar, redirigir en marcha, leer una cita y llevarse el documento. Buscador, páginas y modelo simulados."""
import asyncio
import os
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests" / "e2e"))
pytest.importorskip("playwright.sync_api")
pytestmark = pytest.mark.e2e


@pytest.fixture
def app(tmp_path, monkeypatch):
    import test_e16_investigacion as E
    import uvicorn
    from harness import free_port, seed_onboarding, wait_up
    from playwright.sync_api import sync_playwright
    port = free_port()
    for k, v in {"ENVIRONMENT": "test", "RATE_LIMIT": "0", "DATA_DIR": str(tmp_path), "WORKSPACE": str(tmp_path / "ws"), "SECRETS_BACKEND": "file", "FRONTEND_DIST": str(ROOT / "frontend/dist"),
                 "PORT": str(port), "OLLAMA_BASE_URL": "http://127.0.0.1:9"}.items():
        monkeypatch.setenv(f"ANDROMEDA_{k}", v)
    from app import create_app
    from app.control_plane import research as CR
    from app.core import web_search
    from app.routes import research as RR, studio
    w = E.Mundo()
    w.paso = threading.Event()                                                   # la investigación avanza cuando la prueba quiere

    async def busca(q, n=5):
        while not w.paso.is_set():
            await asyncio.sleep(0.05)
        return await w.search(q)
    monkeypatch.setattr(web_search, "search_web", busca)
    monkeypatch.setattr(RR, "_real_fetch", w.fetch)
    monkeypatch.setattr(studio, "_call", lambda _r, _a, m: (None, m or "qwen", "http://127.0.0.1:9"))
    monkeypatch.setattr(CR, "asker", lambda _c: w.ask)
    srv = uvicorn.Server(uvicorn.Config(create_app(), port=port, log_level="error"))
    hilo = threading.Thread(target=srv.run, daemon=True)
    hilo.start()
    wait_up(port)
    seed_onboarding(port)
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        p = b.new_page(viewport={"width": 1366, "height": 860}, locale="es-ES", device_scale_factor=1)
        p.set_default_timeout(12000)
        errores = []
        p.on("pageerror", lambda e: errores.append(str(e)))
        p.goto(f"http://127.0.0.1:{port}/")
        p.locator("textarea[data-composer]").wait_for()
        yield p, w
        b.close()
        assert errores == []
    w.paso.set()
    srv.should_exit = True
    hilo.join(10)


def _foto(p, nombre):
    if d := os.environ.get("ANDROMEDA_E2E_FOTOS"):
        p.wait_for_timeout(350)
        p.screenshot(path=f"{d}/inv-{nombre}.png")


def _abre(p):
    p.locator(".plus-btn").click()
    p.get_by_test_id("plus-research").click()


def test_investigar_de_principio_a_fin(app):
    from playwright.sync_api import expect
    p, w = app
    _abre(p)
    expect(p.get_by_test_id("research-enable")).to_be_visible()                  # apagado de serie
    _foto(p, "apagado")
    p.get_by_test_id("research-enable").click()
    p.get_by_test_id("research-input").fill("¿Compensa el autoconsumo solar en una empresa?")
    _foto(p, "inicio")
    p.get_by_test_id("research-send").click()
    expect(p.locator('.rs-tasks li[data-s="running"]')).to_contain_text("potencia")
    # en marcha: se le dice por dónde seguir y dónde buscar
    p.get_by_test_id("research-input").fill("Céntrate en las baterías")
    p.get_by_test_id("research-sites-toggle").click()
    p.get_by_test_id("research-sites").fill("ine.es")
    p.get_by_test_id("research-send").click()
    expect(p.locator(".rs-said .wait")).to_have_count(2)
    _foto(p, "marcha")
    # cerrarlo no la para
    p.get_by_test_id("research-close").click()
    expect(p.get_by_test_id("research-panel")).to_have_count(0)
    w.paso.set()
    p.wait_for_timeout(1500)
    _abre(p)
    informe = p.get_by_test_id("research-report")
    expect(informe).to_contain_text("620 euros")
    assert any("site:ine.es" in q for q in w.buscado) and not any("boe.es" in u for u in w.abierto)
    informe.locator(".rs-cite").first.click()
    expect(p.get_by_test_id("research-passage").first.locator("mark")).to_be_visible()
    _foto(p, "informe")
    # acabada, se puede pedir más
    p.get_by_test_id("research-sites").fill("")
    p.get_by_test_id("research-input").fill("Y las ayudas")
    w.replan = lambda _p: {"keep": [], "queries": ["ayudas a empresas"]}
    p.get_by_test_id("research-send").click()
    expect(informe).to_contain_text("45 %", timeout=20000)
    # el documento se abre en su entorno con los enlaces
    p.get_by_test_id("research-doc").click()
    p.locator('.ax-shell[data-type="docs"]').wait_for(timeout=20000)
    expect(p.locator(".ax-shell a[href*=':~:text=']").first).to_be_visible()
    _foto(p, "documento")


def test_parar_seguir_y_borrar(app):
    from playwright.sync_api import expect
    p, w = app
    _abre(p)
    p.get_by_test_id("research-enable").click()
    p.get_by_test_id("research-input").fill("Autoconsumo")
    p.keyboard.press("Enter")
    p.get_by_test_id("research-stop").click()
    expect(p.locator(".rs-now")).to_contain_text("Parada")
    w.paso.set()
    p.get_by_role("button", name="Seguir").click()
    expect(p.get_by_test_id("research-report")).to_be_visible()
    p.locator(".rs-ib.back").click()
    fila = p.locator(".rs-runs li")
    expect(fila).to_contain_text("Autoconsumo")
    fila.hover()
    fila.get_by_role("button", name="Borrar").click()
    expect(fila).to_have_count(0)
