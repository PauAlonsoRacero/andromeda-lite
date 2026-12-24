"""CODE-07: la cola de rehacer sobrevive a recargar la ventana (conversación + código) y no se pega si la conversación siguió."""
import json
import pathlib
import sys
import time

from playwright.sync_api import expect, sync_playwright

PORT, PROJ, OUT, DATA = sys.argv[1], pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3]), pathlib.Path(sys.argv[4])
OUT.mkdir(parents=True, exist_ok=True)
PROJ.mkdir(parents=True, exist_ok=True)
F = PROJ / "existente.txt"
F.write_bytes(b"viejo\r\n")


def esperar_archivo(valor, intentos=80):
    for _ in range(intentos):
        if F.read_bytes() == valor:
            return
        pg.wait_for_timeout(250)
    assert F.read_bytes() == valor, F.read_bytes()


def turno(texto, esperado, previo):
    ta = pg.locator("textarea")
    expect(ta).to_be_enabled(timeout=15000)
    F.write_bytes(previo)
    ta.click(); ta.type(texto); pg.keyboard.press("Enter")
    esperar_archivo(esperado)
    expect(pg.locator(".msg-ai").last).to_be_visible(timeout=15000)
    pg.wait_for_function("() => !document.querySelector('.msg-ai .think-dot')", timeout=20000)


def abrir_code():
    pg.locator(".sb-mode button").nth(1).click()


with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_context(viewport={"width": 1400, "height": 900}).new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)
    fid = pg.evaluate("""async (path) => { const r = await fetch('/api/code/folders', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({path})}); const d = await r.json(); return d.id || d.folder.id }""", str(PROJ))
    pg.evaluate("(cfg) => localStorage.setItem('andromeda_code_cfg', JSON.stringify(cfg))", {"on": True, "folderId": fid, "profile": "", "permission": "accept_edits", "projectMcp": False})
    pg.reload(); pg.wait_for_selector("textarea", timeout=20000)
    abrir_code()
    turno("[[aprobar]] primero", b"nuevo\n", b"viejo\r\n")
    turno("[[aprobar]] segundo", b"nuevo\n", b"intermedio\n")
    expect(pg.locator(".msg-user")).to_have_count(2)
    pg.get_by_test_id("code-dock-toggle").click()                       # primero sale el resumen: Hilos, Contexto y paneles
    pg.get_by_test_id("code-launch-changes").click()
    pg.locator(".code-cp").first.click()                      # el más reciente = el segundo turno
    pg.get_by_test_id("rewind-open").click()
    pg.get_by_test_id("rewind-both").check()
    pg.get_by_test_id("rewind-go").click()
    expect(pg.get_by_test_id("rewind-redo")).to_be_visible(timeout=10000)
    esperar_archivo(b"intermedio\n")                          # el código volvió a justo antes del segundo turno
    expect(pg.locator(".msg-user")).to_have_count(1)          # y la conversación también

    # La cola está en el DISCO del servidor (no solo en memoria de la ventana)
    limite = time.time() + 10                                 # se escribe tras responder: se espera al archivo
    while not (DATA / "rewind_queue.json").exists() and time.time() < limite:
        time.sleep(0.1)
    cola = json.loads((DATA / "rewind_queue.json").read_text(encoding="utf-8"))["queues"]
    (conv, rec), = cola.items()
    assert rec["chat"] is True and len(rec["messages"]) == 2 and rec["pre_cp"] and rec["fid"] == fid
    assert (DATA / "rewind_queue.json").stat().st_size > 0

    # Recargar la ventana pierde la memoria; abrir la conversación recupera «Rehacer» desde el servidor
    pg.reload(); pg.wait_for_selector("textarea", timeout=20000)
    abrir_code()
    pg.locator(".sb-row", has_text="primero").first.click()
    expect(pg.locator(".msg-user")).to_have_count(1, timeout=15000)
    expect(pg.get_by_test_id("code-dock-news")).to_be_visible(timeout=15000)   # avisa de que hay algo que rehacer
    pg.get_by_test_id("code-dock-toggle").click()                       # primero sale el resumen: Hilos, Contexto y paneles
    pg.get_by_test_id("code-launch-changes").click()
    expect(pg.get_by_test_id("rewind-redo")).to_be_visible(timeout=15000)
    pg.screenshot(path=str(OUT / "rehacer-tras-recargar.png"))
    pg.get_by_test_id("rewind-redo").click()
    expect(pg.locator(".msg-user")).to_have_count(2, timeout=15000)       # vuelve la conversación retirada
    esperar_archivo(b"nuevo\n")                                           # y el código
    expect(pg.get_by_test_id("rewind-redo")).to_have_count(0)
    limite = time.time() + 10                                             # se borra tras pintar la interfaz: se espera al archivo
    while (DATA / "rewind_queue.json").exists() and time.time() < limite:
        time.sleep(0.1)
    assert not (DATA / "rewind_queue.json").exists(), "rehacer consume la cola"
    assert not errs, errs
    b.close()
