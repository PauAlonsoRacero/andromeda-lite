"""Equipo de agentes de Andromeda Code (23-dic) en Chromium real: vistos buenos del proyecto, cambio grande, página comprobada y modo automático."""
import json
import os

import pytest
from test_e2e_code_funciona import code, entrar
from test_e2e_code_orquestador import foto, guion

from app.execution.page_check import find_browser

AGENTE = "---\nname: pintor\ndescription: Pinta la interfaz\ntools: [read_file, write_file]\nrole: worker\nisolation: copy\n---\nPinta.\n"
PAGINA = """<!doctype html><html lang="es"><head><meta charset="utf-8"><title>Tienda</title><meta name="viewport" content="width=device-width">
<style>body{font:16px system-ui;margin:0;padding:48px;background:#f6f4ef}h1{font-size:40px}</style></head>
<body><h1>Tienda</h1><p>Abierta de lunes a viernes.</p><script src="app.js"></script></body></html>"""


@pytest.fixture(autouse=True)
def navegador(monkeypatch):
    from playwright.sync_api import sync_playwright
    if not find_browser():
        with sync_playwright() as pw:
            monkeypatch.setenv("ANDROMEDA_BROWSER", os.environ.get("ANDROMEDA_BROWSER") or os.path.realpath(pw.chromium.executable_path))


def panel(p):
    p.get_by_test_id("code-dock-toggle").click()
    p.get_by_test_id("code-launch-agents").click()
    p.get_by_test_id("agents-pane").wait_for()


@pytest.mark.e2e
def test_visto_bueno_de_agentes_y_de_un_cambio_grande(tmp_path):
    from playwright.sync_api import expect
    with code(tmp_path) as (p, root):
        (root / ".andromeda" / "agents").mkdir()
        (root / ".andromeda" / "agents" / "pintor.md").write_text(AGENTE, encoding="utf-8")
        (root / ".andromeda" / "settings.json").write_text(json.dumps({"permissions": {"allow": ["run_command(git status)"]}}), encoding="utf-8")
        panel(p)
        espera = p.get_by_test_id("agents-waiting")
        expect(p.get_by_test_id("agents-pane")).not_to_contain_text("pintor")                 # sin confiar en la carpeta, lo suyo no cuenta
        p.get_by_role("switch", name="Confío en esta carpeta").click()
        expect(espera).to_contain_text("trabaja en una copia")
        expect(espera).to_contain_text("run_command(git status)")
        p.wait_for_timeout(400)
        foto(p, "equipo")
        p.get_by_test_id("agents-approve-pintor").click()
        expect(p.get_by_test_id("agents-pane").locator(".agp-list")).to_contain_text("pintor")
        p.get_by_test_id("agents-approve-settings.json").click()
        expect(espera).to_have_count(0)
        p.get_by_role("switch", name="Preguntar antes de cambiar más de 3 archivos").click()
        expect(p.get_by_role("switch", name="Preguntar antes de cambiar más de 3 archivos")).to_have_attribute("aria-checked", "true")

        for _ in range(2):                                                       # Preguntar → Aceptar ediciones → Automático
            p.locator("textarea[data-composer]").focus()
            p.keyboard.press("Shift+Tab")
        expect(p.get_by_test_id("perm-live")).to_contain_text("Automático")
        pasos = [{"name": "write_file", "args": {"path": f"nota{i}.txt", "content": "hola"}} for i in range(5)]
        p.locator("textarea[data-composer]").fill("Crea las notas " + guion(*pasos, {"dice": "Notas creadas"}))
        p.keyboard.press("Enter")
        tarjeta = p.get_by_test_id("approval-card")
        expect(tarjeta).to_contain_text("¿Sigue con el cambio?", timeout=30000)
        expect(tarjeta).to_contain_text("nota3.txt")
        assert len(list(root.glob("nota*.txt"))) == 3
        p.wait_for_timeout(500)
        foto(p, "visto-bueno")
        tarjeta.get_by_test_id("approval-once").click()
        for _ in range(100):                                                     # el texto del cierre ya está en la petición: se esperan los archivos
            if len(list(root.glob("nota*.txt"))) == 5:
                break
            p.wait_for_timeout(200)
        assert len(list(root.glob("nota*.txt"))) == 5
        expect(tarjeta).to_have_count(0)


@pytest.mark.e2e
def test_la_pagina_cambiada_se_abre_y_queda_en_revision(tmp_path):
    from playwright.sync_api import expect
    with code(tmp_path) as (p, root):
        (root / "index.html").write_text(PAGINA, encoding="utf-8")
        p.evaluate("() => { const c = JSON.parse(localStorage.andromeda_code_cfg); c.permission = 'accept_edits'; localStorage.andromeda_code_cfg = JSON.stringify(c) }")
        p.reload()
        entrar(p)
        p.locator("textarea[data-composer]").fill("Añade app.js " + guion({"name": "write_file", "args": {"path": "app.js", "content": "document.title = 'Tienda abierta'\n"}},
                                                                         {"dice": "Añadido"}))
        p.keyboard.press("Enter")
        expect(p.locator(".code-main")).to_contain_text("Añadido", timeout=40000)
        p.get_by_test_id("code-dock-toggle").click()
        p.get_by_test_id("code-launch-changes").click()
        fila = p.get_by_test_id("review-check").filter(has_text="index.html")
        expect(fila).to_have_attribute("data-state", "passed", timeout=20000)
        expect(p.get_by_test_id("review-check").filter(has_text="Búsqueda de errores")).to_have_count(1)
        fila.get_by_role("button").click()
        expect(fila.locator("pre")).to_contain_text("Tienda abierta")
        for vista in ("desktop", "mobile"):
            p.wait_for_function("v => document.querySelector(`.rev-shots [data-view=${v}]`)?.naturalWidth > 0", arg=vista)
        p.wait_for_timeout(400)
        foto(p, "pagina-comprobada")
