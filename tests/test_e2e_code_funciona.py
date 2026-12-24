"""Andromeda Code de principio a fin (22-dic): editar, ejecutar, recordar, detener, recuperar la tarea y carpeta ocupada, en la interfaz real."""
import json
import re
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent / "e2e"))
EDITA = {"name": "edit_file", "args": {"path": "calc.py", "find": "a - b", "replace": "a + b"}}


@contextmanager
def code(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright
    with stack(tmp_path, fake_ollama=True) as (port, ws), sync_playwright() as pw:
        browser = pw.chromium.launch()
        p = browser.new_page(viewport={"width": 1350, "height": 860}, locale="es-ES")
        p.set_default_timeout(12000)
        errores = []
        p.on("pageerror", lambda e: errores.append(str(e)))
        p.goto(f"http://127.0.0.1:{port}/")
        p.locator("textarea[data-composer]").wait_for()
        root = ws / "mi-app"
        (root / ".andromeda" / "commands").mkdir(parents=True)
        (root / ".andromeda" / "commands" / "mirar.md").write_text("Mira $ARGUMENTS despacio", encoding="utf-8")
        (root / "calc.py").write_text("def suma(a, b):\n    return a - b\n", encoding="utf-8")
        subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
        p.evaluate("""async path=>{
          const r=await fetch('/api/code/folders',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({path})})
          const d=await r.json()
          localStorage.setItem('andromeda_code_cfg',JSON.stringify({on:true,folderId:d.id||d.folder.id,permission:'ask'}))
        }""", str(root))
        p.reload()
        entrar(p)
        yield p, root
        assert not errores, errores
        browser.close()


def entrar(p):
    p.locator("textarea").first.wait_for()
    p.locator(".sb-mode button").nth(1).click()
    p.get_by_test_id("code-composer-bar").wait_for()


def pide(p, texto, *pasos):
    p.locator("textarea[data-composer]").fill(texto + (" [[guion" + json.dumps(pasos) + "]]" if pasos else ""))
    p.keyboard.press("Enter")


@pytest.mark.e2e
def test_editar_ejecutar_y_recordar(tmp_path):
    from playwright.sync_api import expect
    with code(tmp_path) as (p, root):
        # redactado como una persona: antes se tomaba por una pregunta y el agente se quedaba sin poder editar
        pide(p, "Hay un fallo en suma, arréglalo y compruébalo.", EDITA, {"name": "run_command", "args": {"command": "git status --short"}})
        p.get_by_test_id("approval-once").click()                                    # sin tarjeta de plugins por medio
        expect(p.locator(".ag-stat").first).to_contain_text("+1")
        expect(p.get_by_test_id("approval-once")).to_be_visible()                    # el comando pide permiso aparte
        assert "a + b" in (root / "calc.py").read_text(encoding="utf-8")
        p.get_by_test_id("approval-once").click()
        expect(p.locator(".code-main")).to_contain_text("Terminado del todo.")
        expect(p.locator(".next-step, .nextstep")).to_have_count(0)
        pide(p, "¿Y ahora?", {"sesion": True})
        expect(p.locator(".code-main")).to_contain_text("recuerda:sí")


@pytest.mark.e2e
def test_enviar_antes_de_que_llegue_la_lista_de_modelos(tmp_path):
    """Recién abierta, la app contestaba «No hay ningún modelo instalado» si se enviaba antes de tener la lista."""
    from playwright.sync_api import expect
    with code(tmp_path) as (p, _root):
        espera, abierta = [], []
        p.route("**/api/models/ollama*", lambda r: r.continue_() if abierta else espera.append(r))       # la lista no llega hasta después de enviar
        p.reload()
        entrar(p)
        pide(p, "Mira el estado", {"name": "run_command", "args": {"command": "git status --short"}})
        expect(p.locator(".msg-ai")).to_have_count(1)
        p.wait_for_timeout(500)
        abierta.append(1)
        for r in espera:
            r.continue_()
        p.get_by_test_id("approval-once").click()
        expect(p.locator(".code-main")).to_contain_text("Terminado del todo.")


@pytest.mark.e2e
def test_detener_con_esc_y_seguir(tmp_path):
    from playwright.sync_api import expect
    with code(tmp_path) as (p, _root):
        main = p.locator(".code-main")
        pide(p, "Escribe algo largo", {"dice": "uno dos tres cuatro " * 60, "cada": .1})
        expect(p.locator(".md-live").last).to_contain_text("tres")                   # el texto se ve mientras se genera
        p.locator("textarea[data-composer]").focus()
        p.keyboard.press("Escape")
        expect(p.locator(".md-live")).to_have_count(0)
        assert len(re.findall(r"uno dos tres", main.inner_text())) > 60              # lo ya escrito no se pierde (60 son las de la petición)
        pide(p, "sigue", {"dice": "Aquí continúo."})
        expect(main).to_contain_text(re.compile(r"\]\].*Aquí continúo\.", re.S))
        expect(p.get_by_test_id("code-busy")).to_have_count(0)


@pytest.mark.e2e
def test_recargar_no_deja_la_tarea_huerfana_y_la_carpeta_se_puede_liberar(tmp_path):
    from playwright.sync_api import expect
    with code(tmp_path) as (p, root):
        pide(p, "Edita calc", EDITA)
        p.get_by_test_id("approval-once").wait_for()
        p.reload()
        entrar(p)
        p.locator(".sb-row", has_text="Edita calc").first.click()
        expect(p.get_by_test_id("approval-once")).to_be_visible()                    # vuelve el permiso que esperaba
        p.locator("aside button", has_text="Nueva sesión").first.click()
        pide(p, "Crea nota", {"name": "write_file", "args": {"path": "nota.txt", "content": "x"}})
        p.get_by_test_id("folder-busy-stop").click()
        expect(p.locator(".code-main")).to_contain_text("Crea nota")
        p.wait_for_function("()=>document.querySelector('.code-main').innerText.includes('Terminado del todo.')||document.querySelector('[data-testid=approval-once]')")
        if p.get_by_test_id("approval-once").count():
            p.get_by_test_id("approval-once").click()
        expect(p.locator(".code-main")).to_contain_text("Terminado del todo.")
        assert (root / "nota.txt").exists()
        assert "a - b" in (root / "calc.py").read_text(encoding="utf-8")             # la tarea detenida no llegó a escribir


@pytest.mark.e2e
def test_comandos_de_code(tmp_path):
    from playwright.sync_api import expect
    with code(tmp_path) as (p, _root):
        nota = p.locator(".slash-note")
        pide(p, "/doctor")
        expect(nota).to_contain_text("mi-app")
        pide(p, "/plan")
        expect(p.get_by_test_id("perm-plan-note")).to_be_visible()
        pide(p, "/plan")
        expect(p.get_by_test_id("perm-plan-note")).to_have_count(0)
        pide(p, "/agents")
        expect(nota).to_contain_text("explorador")
        pide(p, "/diff")
        expect(p.locator("#code-tp-changes")).to_be_visible()
        pide(p, "/mirar calc.py")
        expect(p.locator("textarea[data-composer]")).to_have_value("Mira calc.py despacio")
