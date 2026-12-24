"""ARCHIVOS (23-dic), en la interfaz real: lo creado se ve y se abre en Code, en el hilo y en el chat, siempre desde su carpeta."""
import json
import os
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent / "e2e"))
from tests.test_e2e_code_funciona import code, entrar, pide  # noqa: E402

CSS = {"name": "write_file", "args": {"path": "web/estilo.css", "content": "h1{color:rgb(1,2,3)}"}}
HTML = {"name": "write_file", "args": {"path": "web/index.html", "content": "<link rel=stylesheet href=estilo.css><h1>PAGINA BUENA</h1>"}}
DOC = {"name": "create_document", "args": {"path": "informe.docx", "spec": {"version": 1, "format": "docx", "title": "Informe",
                                           "blocks": [{"type": "paragraph", "text": "TEXTO DEL INFORME"}]}}}
MD = {"name": "write_file", "args": {"path": "notas.md", "content": "# Notas\n\nhola"}}


def _foto(p, nombre):
    if d := os.environ.get("ANDROMEDA_FOTOS"):
        p.screenshot(path=f"{d}/{nombre}.png")


def _permiso(p, valor="accept_edits"):
    p.evaluate("v=>{const c=JSON.parse(localStorage.getItem('andromeda_code_cfg'));localStorage.setItem('andromeda_code_cfg',JSON.stringify({...c,permission:v}))}", valor)
    with p.expect_response("**/api/models/ollama*"):                                                    # sin la lista de modelos el agente no arranca
        p.reload()
    entrar(p)


def _permite_hasta_acabar(p):
    """Los documentos piden permiso también con «Aceptar ediciones»."""
    from playwright.sync_api import expect
    # Si tarda menos de 1 s, la cabecera dice «Terminado · n pasos» en vez de «Trabajó durante…» (AgentSteps.jsx).
    fin = p.locator(".msg-ai").last.locator(".ag-head").filter(has_text=re.compile("Trabajó durante|Worked for|Terminado|Done")).first
    boton = p.locator(".apc-host button").filter(has_text=re.compile(r"^(Allow once|Permitir una vez|Permitir|Allow)"))
    for _ in range(60):
        if fin.count():
            break
        if boton.count():
            boton.first.click()
        p.wait_for_timeout(300)
    expect(fin).to_be_visible()


def _abre_y_comprueba(p, tarjeta):
    from playwright.sync_api import expect
    expect(tarjeta.frame_locator("iframe").locator("h1")).to_have_text("PAGINA BUENA")            # portada: el archivo de SU carpeta
    tarjeta.locator(".fc-main").click()
    h1 = p.locator(".preview-panel").frame_locator("iframe").locator("h1")
    expect(h1).to_have_text("PAGINA BUENA")
    return h1


@pytest.mark.e2e
def test_en_code_se_ve_y_se_abre_lo_creado(tmp_path):
    from playwright.sync_api import expect
    with code(tmp_path) as (p, root):
        (root.parent / "web").mkdir()
        (root.parent / "web" / "index.html").write_text("<h1>OTRA PAGINA</h1>", encoding="utf-8")      # mismo nombre en la carpeta de trabajo
        _permiso(p)
        pide(p, "Crea una página web en web/index.html y un informe.docx", CSS, HTML, DOC)
        _permite_hasta_acabar(p)
        tarjetas = p.locator(".msg-ai").last.get_by_test_id("file-card")
        expect(tarjetas).to_have_count(3)
        pagina = tarjetas.filter(has=p.locator("[title='web/index.html']"))
        informe = tarjetas.filter(has=p.locator("[title$='informe.docx']"))
        p.wait_for_timeout(1200)
        _foto(p, "code")
        expect(informe.frame_locator("iframe").locator("body")).to_contain_text("TEXTO DEL INFORME")
        h1 = _abre_y_comprueba(p, pagina)
        assert h1.evaluate("e=>getComputedStyle(e).color") == "rgb(1, 2, 3)"                         # su CSS relativo también
        p.wait_for_timeout(500)
        _foto(p, "code-abierto")
        p.keyboard.press("Escape")
        p.reload()                                                                                      # y sigue ahí al volver
        entrar(p)
        expect(p.locator(".msg-ai").last.get_by_test_id("file-card")).to_have_count(3)


@pytest.mark.e2e
def test_en_el_hilo_se_ve_y_se_abre_lo_creado(tmp_path):
    from playwright.sync_api import expect
    with code(tmp_path) as (p, root):
        (root.parent / "informe.md").write_text("OTRO INFORME", encoding="utf-8")                       # mismo nombre en la carpeta de trabajo
        _permiso(p)
        pide(p, "hola", {"dice": "Hola."})
        expect(p.get_by_text("Hola.", exact=True)).to_be_visible(timeout=20000)
        p.evaluate("""async task=>{
          const f=JSON.parse(localStorage.getItem('andromeda_code_cfg')).folderId
          const m=((await (await fetch('/api/models/ollama')).json()).models||[]).map(m=>m.name||m)[0]
          const r=await fetch('/api/code/threads',{method:'POST',headers:{'Content-Type':'application/json'},
            body:JSON.stringify({folder_id:f,title:'Escribir el informe',task,model:m,opts:{permission_mode:'accept_edits'}})})
          if(!r.ok) throw new Error(await r.text())
        }""", "Escribe el archivo informe.md con un resumen de prueba")
        p.get_by_test_id("code-dock-toggle").click()
        p.get_by_test_id("code-launch-threads").click()
        p.locator("[data-testid^=thr-item-]").first.click()
        vista = p.get_by_test_id("thread-view")
        expect(vista.get_by_text("Listo: he creado informe.md")).to_be_visible(timeout=30000)
        tarjetas = vista.get_by_test_id("file-card")
        expect(tarjetas).to_have_count(1)
        expect(tarjetas.first.locator(".fc-cover")).to_contain_text("Informe")
        expect(tarjetas.first.locator(".fc-cover")).not_to_contain_text("OTRO")
        marca = tarjetas.first.evaluate_handle("e=>(e.dataset.misma='1',e)")
        p.wait_for_timeout(7000)                                                                       # pasa al menos un sondeo: no se vuelve a montar
        assert marca.evaluate("e=>e.isConnected")
        _foto(p, "hilo")
        tarjetas.first.locator(".fc-main").click()
        expect(p.locator(".preview-panel .preview-md h1")).to_contain_text("Informe")


@pytest.mark.e2e
def test_en_el_chat_presentacion_y_documento(tmp_path):
    from harness import enable_agent, stack
    from playwright.sync_api import expect, sync_playwright
    ppt = {"name": "create_presentation", "args": {"path": "charla.pptx", "content": "# Mi charla\nSub\n\n## Puntos\n- uno\n- dos"}}
    with stack(tmp_path, fake_ollama=True) as (port, ws), sync_playwright() as pw:
        b = pw.chromium.launch()
        p = b.new_page(viewport={"width": 1350, "height": 860})
        p.set_default_timeout(12000)
        p.goto(f"http://127.0.0.1:{port}/")
        p.locator("textarea").first.wait_for()
        enable_agent(p)
        pide(p, "Crea el archivo notas.md y la presentación charla.pptx", MD, ppt)
        _permite_hasta_acabar(p)
        tarjetas = p.locator(".msg-ai").last.get_by_test_id("file-card")
        expect(tarjetas).to_have_count(2)
        expect(tarjetas.filter(has=p.locator("[title='charla.pptx']")).frame_locator("iframe").locator("body")).to_contain_text("Mi charla")
        p.wait_for_timeout(1200)
        _foto(p, "chat")
        tarjetas.filter(has=p.locator("[title='charla.pptx']")).locator(".fc-main").click()
        expect(p.locator(".preview-panel").frame_locator("iframe").locator("body")).to_contain_text("Mi charla")
        b.close()


@pytest.mark.e2e
def test_la_tarjeta_de_un_artefacto_lo_abre_en_su_entorno(tmp_path):
    from playwright.sync_api import expect
    art = {"name": "artifact_create", "args": {"type": "docs", "title": "Plan anual", "markdown": "# Plan anual\n\nTEXTO DEL PLAN"}}
    with code(tmp_path) as (p, _root):
        pide(p, "Crea un documento con el plan anual", art)
        _permite_hasta_acabar(p)
        tarjeta = p.locator(".msg-ai").last.get_by_test_id("file-card").filter(has_text="Plan anual")
        expect(tarjeta).to_have_count(1)
        _foto(p, "artefacto")
        tarjeta.locator(".fc-main").click()
        expect(p.get_by_text("TEXTO DEL PLAN").first).to_be_visible(timeout=15000)
        _foto(p, "artefacto-abierto")
