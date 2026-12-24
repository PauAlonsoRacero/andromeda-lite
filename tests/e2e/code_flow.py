"""Modo Andromeda Code: registrar carpeta, trabajar en ella con «Aceptar ediciones», ver el diff y deshacer.
Uso: python code_flow.py <proyecto> <workspace_por_defecto> <capturas> <puerto_backend>"""
import pathlib
import re
import sys

from playwright.sync_api import expect, sync_playwright

PROJ, WS, OUT, PORT = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3]), sys.argv[4]
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1400, "height": 900})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)      # el arranque deja hecho el onboarding (harness.stack)
    pg.locator(".sb-mode button").nth(1).click()                                  # «Code» es el segundo icono junto al título (barra izquierda)
    expect(pg.locator(".code-view")).to_be_visible(timeout=10000)
    expect(pg.locator(".code-side")).to_have_count(0)                              # UX-001: sin carpeta no hay panel (estado vacío solo en el centro)
    assert pg.get_by_role("button", name="Agent", exact=True).count() == 0, "en Code no hay interruptor de agente"
    pg.locator("textarea").fill("hola")                                            # sin carpeta: avisa en vez de escribir en el workspace
    pg.keyboard.press("Enter")
    expect(pg.get_by_text("Choose a folder for the agent to work in").first).to_be_visible(timeout=10000)
    pg.get_by_test_id("code-composer-bar").get_by_role("combobox", name=re.compile("^Folder:")).click()                          # abre el desplegable de carpeta (el campo de ruta vive en su pie)
    pg.get_by_placeholder("Absolute path of the project folder").fill(str(PROJ))
    pg.get_by_role("button", name="Add", exact=True).click()
    # ACC-00 V8: la conversación ya tiene el «hola» de arriba, así que el estado vacío (CodeStart, `code-start-ready`) no se
    # pinta; además la carpeta de pytest vive en un directorio temporal y codeLayout.isTempFolder la trata como «gone».
    # Lo que se comprueba es lo que importa: la carpeta quedó elegida en la barra del compositor y sigue sin panel lateral.
    expect(pg.get_by_test_id("code-composer-bar")).to_contain_text(PROJ.name, timeout=10000)
    expect(pg.locator(".code-side")).to_have_count(0)                              # carpeta elegida: sin panel hasta que haya contenido
    pg.get_by_role("combobox", name=re.compile(r"^Permissions", re.I)).click()          # UX-001: permisos en un desplegable de la fila
    pg.get_by_role("option", name=re.compile("Accept edits", re.I)).click()
    pg.screenshot(path=str(OUT / "code-1-panel.png"))
    pg.locator("textarea").fill("Escribe el archivo informe.md con un resumen de prueba")
    pg.keyboard.press("Enter")
    expect(pg.get_by_text("Listo: he creado informe.md")).to_be_visible(timeout=30000)
    assert (PROJ / "informe.md").read_text(encoding="utf-8").startswith("# Informe"), "no escribió en la carpeta Code"
    assert not (WS / "informe.md").exists(), "escribió en el workspace por defecto"
    expect(pg.get_by_test_id("code-dock-news")).to_be_visible(timeout=10000)      # ya hay cambios: un punto avisa…
    expect(pg.get_by_test_id("code-panel")).to_have_count(0)                       # …pero el panel no se abre solo
    pg.get_by_test_id("code-dock-toggle").click()                       # primero sale el resumen: Hilos, Contexto y paneles
    pg.get_by_test_id("code-launch-changes").click()
    expect(pg.get_by_test_id("code-panel")).to_be_visible()
    pg.locator(".code-cp").first.click()
    expect(pg.locator(".code-diff .d-add").first).to_contain_text("# Informe", timeout=10000)
    pg.screenshot(path=str(OUT / "code-2-diff.png"))
    for tab in ("Git", "Terminal", "MCP"):
        pg.get_by_test_id("code-panel-add").click()                              # «+» del panel: el resto de paneles
        pg.get_by_test_id(f"code-panel-add-{tab.lower()}").click()
        pg.get_by_role("tab", name=tab, exact=True).click()
        pg.wait_for_timeout(300)
        if tab == "Terminal":
            pg.locator(".xterm").first.click()                                   # UX-002: terminal interactivo (xterm), ya no «Run»
            pg.keyboard.type("echo hola-$((20+22))\n")
            expect(pg.locator(".xterm-rows").first).to_contain_text("hola-42", timeout=15000)
        pg.screenshot(path=str(OUT / f"code_{tab.lower()}.png"))
    pg.get_by_test_id("code-panel-home").click()                    # con el lateral lleno, Revisión puede estar en «⋯»: se llega por el resumen
    pg.get_by_test_id("code-launch-changes").click()
    expect(pg.get_by_role("tab", name=re.compile(r"^Review\b"))).to_be_visible()    # el contador forma parte del nombre («Review: 1»)
    pg.get_by_role("button", name="Undo this change").click()
    expect(pg.get_by_text("Change undone").first).to_be_visible(timeout=10000)
    assert not (PROJ / "informe.md").exists(), "deshacer no quitó el archivo"
    # ── Historiales separados: el chat de Code NO aparece en el chat normal y se puede convertir de uno a otro ──
    side = pg.locator("aside.sidebar-open")

    chats = side.locator(".sb-chat").filter(has_not_text="New conversation")   # sin la conversación vacía que crea volver desde otra página

    def go_code():
        """Code es un modo de la barra superior; fuera de chat/code el selector no existe, así que se vuelve antes por «Nueva conversación»."""
        pg.locator(".sb-mode button").nth(1).click()
    expect(chats).to_have_count(1)                              # en la pestaña Code: solo chats de Code
    pg.locator(".sb-mode button").nth(0).click()                 # volver al modo Chat (Analytics vive ahora dentro de «Más»)
    pg.wait_for_timeout(400)
    expect(chats).to_have_count(0)                              # fuera de Code: el historial normal está vacío
    go_code()
    expect(chats).to_have_count(1)
    expect(pg.get_by_text("Escribe el archivo informe.md con un resumen de prueba").first).to_be_visible(timeout=10000)   # se recupera el chat de Code
    pg.locator(".sb-row").first.hover()
    pg.locator(".sb-row").first.locator(".sb-more-btn").click()
    expect(pg.get_by_role("menuitem", name=re.compile("Move to normal chat"))).to_be_visible()
    pg.get_by_role("menuitem", name=re.compile("Move to normal chat")).click(timeout=4000)
    dlg = pg.get_by_role("dialog")
    expect(dlg).to_contain_text("no longer tied to a folder")                      # lista las consecuencias antes de confirmar
    pg.screenshot(path=str(OUT / "convert-to-chat.png"))
    dlg.get_by_role("button", name="Convert to chat", exact=True).click()
    expect(pg.locator(".code-side")).to_have_count(0, timeout=10000)               # pasó a la pestaña Chat
    expect(chats).to_have_count(1)
    expect(pg.get_by_text("Escribe el archivo informe.md con un resumen de prueba").first).to_be_visible()   # los mensajes se conservan
    go_code()
    expect(chats).to_have_count(0)                              # y ya no está en el historial de Code
    side.locator("button", has_text="New session").first.click()                   # (en Code «Nueva sesión» crea un chat de Code vacío)
    pg.locator(".sb-mode button").nth(0).click()                 # vuelve al modo Chat
    chats.first.click()                                         # abre el chat convertido en la pestaña Chat
    expect(pg.get_by_text("Escribe el archivo informe.md con un resumen de prueba").first).to_be_visible(timeout=10000)
    pg.locator(".plus-btn").click()
    pg.get_by_role("menuitem", name=re.compile("Move to Code")).click()
    dlg = pg.get_by_role("dialog")
    expect(dlg).to_contain_text("always on")
    expect(dlg.locator("select")).to_have_count(0)                                 # recuerda la carpeta anterior: no la vuelve a pedir
    dlg.get_by_role("button", name="Convert to Code", exact=True).click()
    expect(pg.get_by_test_id("code-composer-bar")).to_contain_text(PROJ.name)       # la carpeta volvió con el chat (ACC-00 V8: `.code-side-folder` ya no existe; la carpeta se ve en la barra del compositor)
    pg.screenshot(path=str(OUT / "convert-back.png"))
    # ── Chat normal: la barra inferior solo lleva lo esencial; lo demás va en el menú «+» ──
    pg.locator(".sb-mode button").nth(0).click()                 # de Code al modo Chat
    pg.locator("aside.sidebar-open button", has_text="New conversation").first.click()
    pg.locator("aside.sidebar-open button", has_text="Projects").first.click()
    pg.get_by_role("button", name="New conversation", exact=True).first.click()
    pg.wait_for_timeout(500)
    expect(pg.locator(".code-side")).to_have_count(0)
    expect(pg.get_by_test_id("prompt-library")).to_be_visible()
    pg.get_by_test_id("chat-modes").click()
    for item in ("Create image", "Read replies aloud"):
        expect(pg.get_by_role("menuitemcheckbox", name=item)).to_be_visible()
    pg.keyboard.press("Escape")
    pg.locator("textarea").fill("Test")
    expect(pg.get_by_test_id("improve-draft")).to_be_visible()
    pg.locator("textarea").fill("")
    pg.locator(".plus-btn").click()
    expect(pg.get_by_role("menuitem", name="Attach", exact=True)).to_be_focused()
    pg.keyboard.press("ArrowRight")
    for item in ("Attach files", "Attach folder", "Add images"):
        expect(pg.get_by_role("menuitem", name=item)).to_be_visible()
    pg.keyboard.press("ArrowLeft")
    expect(pg.get_by_role("menuitem", name="Attach", exact=True)).to_be_focused()
    pg.wait_for_timeout(400)
    tapado = pg.evaluate("""() => { const b = document.querySelector('[data-menu=attach] button'); const r = b.getBoundingClientRect();
      const e = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2); return !(e && e.closest('[data-menu=attach]')) }""")
    assert not tapado, "el menú «+» queda recortado o tapado (la tarjeta de cristal corta lo que sobresale)"
    pg.wait_for_timeout(500)
    pg.screenshot(path=str(OUT / "chat-plus-menu.png"))
    pg.keyboard.press("Escape")
    # ── Ajustes → Voz: apagada por defecto, voz y velocidad en su propio apartado ──
    pg.evaluate("() => window.dispatchEvent(new CustomEvent('andromeda:open-settings', { detail: 'voice' }))")
    pg.wait_for_timeout(800)
    expect(pg.get_by_text("Read aloud", exact=True).first).to_be_visible(timeout=10000)
    assert pg.get_by_role("switch", name=re.compile("Read replies aloud")).first.get_attribute("aria-checked") == "false", "la lectura en voz alta debe ir apagada"
    expect(pg.get_by_text("Local neural voice", exact=True)).to_be_visible(timeout=10000)     # voz neuronal local, a petición
    expect(pg.locator(".vs-voice")).to_have_count(6)
    pg.locator(".vs-voice").first.scroll_into_view_if_needed()
    pg.wait_for_timeout(300)
    pg.locator(".vs-voice").first.get_by_role("button", name="Install").click()
    expect(pg.get_by_role("alertdialog")).to_contain_text("Piper engine")                      # pide consentimiento y dice qué se baja y de dónde
    assert pg.get_by_role("alertdialog").get_by_text("Accept").count() + pg.get_by_role("alertdialog").get_by_role("button").count() >= 2
    pg.screenshot(path=str(OUT / "settings-voice.png"))
    print("OK errores de página:", errs)
    b.close()
