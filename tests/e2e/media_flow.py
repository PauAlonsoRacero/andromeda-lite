"""Imagen y voz en Chromium: generar imagen (Ollama falso con modelo de imagen) y dictar (micrófono falso).
La transcripción se intercepta: el motor real (whisper) no existe en CI; su lógica se prueba en pytest.
Uso: python media_flow.py <puerto> <carpeta_workspace> <carpeta_capturas>"""
import pathlib
import sys

from playwright.sync_api import expect, sync_playwright

PORT, OUT = sys.argv[1], pathlib.Path(sys.argv[3])
with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"])
    ctx = b.new_context(viewport={"width": 1400, "height": 900}, permissions=["microphone"])
    pg = ctx.new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)      # el arranque deja hecho el onboarding (harness.stack)
    ta = pg.locator("textarea")

    # ── Sin modelo de voz: no se graba; el aviso lleva a Configuración → Voz
    pg.get_by_role("button", name="Dictate").click()
    expect(pg.get_by_text("Dictation needs the voice model.")).to_be_visible()
    pg.get_by_role("button", name="Install it in Settings → Voice").click()
    expect(pg.locator(".cfg-title", has_text="Voice chat")).to_be_visible(timeout=5000)
    pg.keyboard.press("Escape")
    if pg.locator("#and-tooltip").count(): pg.keyboard.press("Escape")
    expect(pg.locator(".cfg-overlay")).to_have_count(0)
    pg.route("**/api/voice/status", lambda r: r.fulfill(status=200, content_type="application/json",
             body='{"stt":{"available":true,"provider":"fake","reasons":[]},"tts":"system","languages":["auto","es","en"]}'))
    # ── Dictado: grabar con micrófono falso → /api/voice/transcribe (interceptado) → texto en el cuadro
    seen = {}
    def handle(route):
        req = route.request
        seen["ctype"] = req.headers.get("content-type", "")
        seen["size"] = len(req.post_data_buffer or b"")
        route.fulfill(status=200, content_type="application/json", body='{"text":"hola desde la voz","provider":"fake"}')
    pg.route("**/api/voice/transcribe*", handle)
    mic = pg.get_by_role("button", name="Dictate")
    mic.click()
    expect(pg.get_by_text("Listening")).to_be_visible()
    pg.wait_for_timeout(900)
    pg.get_by_role("button", name="Stop and transcribe").click()
    expect(ta).to_have_value("hola desde la voz", timeout=10000)
    assert seen["ctype"].startswith("multipart/form-data"), seen
    assert seen["size"] > 100, seen
    pg.screenshot(path=str(OUT / "media-1-dictado.png"))
    ta.fill("")

    # ── Error de dictado legible (motor no disponible → 503)
    pg.unroute("**/api/voice/transcribe*")
    pg.route("**/api/voice/transcribe*", lambda r: r.fulfill(status=503, content_type="application/json",
             body='{"detail":"El dictado local no está disponible: faltan modelos"}'))
    pg.get_by_role("button", name="Dictate").click()
    pg.wait_for_timeout(700)
    pg.get_by_role("button", name="Stop and transcribe").click()
    expect(pg.get_by_text("El dictado local no está disponible")).to_be_visible(timeout=10000)

    # ── Imagen: modo imagen → imagen servida por /api/images/file/…
    pg.get_by_test_id("chat-modes").click()
    pg.get_by_role("menuitemcheckbox", name="Create image").click()
    expect(pg.get_by_text("Describe the image")).to_be_visible()
    ta.fill("un gato astronauta")
    pg.keyboard.press("Enter")
    img = pg.locator(".msg-body img, .markdown img, img[src^='/api/images/file/']").first
    expect(img).to_be_visible(timeout=20000)
    assert pg.evaluate("document.querySelector(\"img[src^='/api/images/file/']\").naturalWidth") == 1
    pg.screenshot(path=str(OUT / "media-2-imagen.png"))
    # /imagen sin activar el modo
    ta.fill("/imagen un perro")
    pg.keyboard.press("Enter")
    expect(pg.locator("img[src^='/api/images/file/']")).to_have_count(2, timeout=20000)
    print("errs", errs)
    assert not errs, errs
