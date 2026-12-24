"""Andromeda Code (23-dic): el chat principal reparte la petición entre agentes, de principio a fin y en Chromium real."""
import json
import os
from pathlib import Path

import pytest
from test_e2e_code_funciona import code, entrar

CAPTURAS = Path(os.environ["ANDROMEDA_CAPTURAS"]) if os.environ.get("ANDROMEDA_CAPTURAS") else None


def guion(*pasos):
    return f"[[guion {json.dumps(list(pasos))}]]"


def reparte(p, texto, *tareas):
    caja = p.locator("textarea[data-composer]")
    caja.fill(f"{texto} [[reparto {json.dumps([dict(id=str(i), after=a, agent=ag, title=ti, task=ta) for i, (ag, ti, ta, a) in enumerate(tareas)])}]]")
    caja.press("Enter")


def foto(p, nombre):
    if CAPTURAS:
        CAPTURAS.mkdir(parents=True, exist_ok=True)
        p.screenshot(path=str(CAPTURAS / f"{nombre}.png"))


@pytest.mark.e2e
def test_el_chat_reparte_en_agentes_y_se_ve_su_trabajo(tmp_path):
    from playwright.sync_api import expect
    with code(tmp_path) as (p, root):
        original = (root / "calc.py").read_text(encoding="utf-8")
        reparte(p, "Mira qué hace calc.py y después añade una nota; ejecuta una prueba",
                ("explorador", "Mirar calc.py", "lee calc.py " + guion({"name": "read_file", "args": {"path": "calc.py"}}, {"dice": "calc.py define la suma"}), []),
                ("programador", "Escribir la nota", "escribe nota.md " + guion({"name": "write_file", "args": {"path": "nota.md", "content": "# Nota\n"}},
                                                                              {"name": "run_command", "args": {"command": "python3 --version"}}, {"dice": "Nota escrita y prueba pasada"}), ["0"]))
        equipo = p.get_by_test_id("agent-team")
        filas = p.get_by_test_id("agent-card")
        expect(filas).to_have_count(2)
        expect(filas.nth(0)).to_have_attribute("data-state", "done", timeout=20000)
        expect(p.get_by_test_id("approval-card")).to_contain_text("python3 --version")          # el comando del agente pregunta como siempre
        expect(filas.nth(1)).to_have_attribute("data-state", "running")
        expect(filas.nth(1).get_by_test_id("activity")).to_be_visible()
        foto(p, "agentes-en-marcha")
        p.get_by_test_id("approval-once").click()
        expect(p.get_by_text("Resumen del chat principal: todo listo.")).to_be_visible(timeout=20000)
        expect(filas.nth(1)).to_have_attribute("data-state", "done")
        assert (root / "nota.md").read_text(encoding="utf-8") == "# Nota\n" and (root / "calc.py").read_text(encoding="utf-8") == original
        # al terminar cada agente queda plegado; abierto enseña sus pasos y su informe
        filas.nth(1).locator(".team-head").click()
        expect(filas.nth(1).get_by_test_id("agent-report")).to_contain_text("Nota escrita y prueba pasada")
        expect(filas.nth(1).locator("button.ag-step")).to_have_count(2)
        expect(equipo).to_contain_text("Programador")
        p.wait_for_timeout(500)
        foto(p, "agentes-terminados")
        p.reload()                                                                                 # queda guardado con la conversación
        entrar(p)
        p.locator(".sb-row", has_text="Mira qué hace").first.click()
        expect(p.get_by_test_id("agent-card")).to_have_count(2)
        expect(p.get_by_test_id("agent-card").nth(1)).to_have_attribute("data-state", "done")
