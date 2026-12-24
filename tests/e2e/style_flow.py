"""Estilo de respuesta: se elige en Ajustes y viaja en la petición del chat.
Uso: python style_flow.py <puerto> <carpeta_workspace> <carpeta_capturas>"""
import json
import pathlib
import sys

from playwright.sync_api import sync_playwright

PORT, OUT = sys.argv[1], pathlib.Path(sys.argv[3])
with sync_playwright() as p:
    b = p.chromium.launch(args=["--disable-3d-apis"])      # sin GPU, el fondo animado (WebGL por software) deja la interfaz a 2-8 fps: se prueba con el fondo fijo
    pg = b.new_page(viewport={"width": 1400, "height": 860})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    cuerpos = []
    pg.on("request", lambda r: cuerpos.append(r.post_data) if r.method == "POST" and r.url.endswith("/api/chat") else None)      # /api/chat/intent no es un turno
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)      # el arranque deja hecho el onboarding (harness.stack)
    # 1) por defecto no se manda estilo propio ("normal")
    pg.locator("textarea").fill("hola")
    pg.keyboard.press("Enter")
    for _ in range(150):                                 # en un equipo cargado la petición tarda más de 1,5 s
        if any(cuerpos):
            break
        pg.wait_for_timeout(100)
    primero = json.loads(next(c for c in cuerpos if c))
    assert primero.get("response_style") == "normal", primero.get("response_style")
    # «Mejorar prompt»: con un modelo simulado que no devuelve texto, avisa en vez de romper ni enviar nada
    pg.locator("textarea").fill("script para ordenar descargas")
    n_antes = len(cuerpos)
    pg.route("**/api/improve", lambda route: route.fulfill(json={"improved": ""}))
    pg.get_by_test_id("improve-draft").click()
    pg.get_by_text("No better version found.").wait_for(timeout=15000)
    assert pg.locator("textarea").input_value() == "script para ordenar descargas"
    assert len(cuerpos) == n_antes, "mejorar no debe enviar el mensaje al chat"
    pg.locator("textarea").fill("")
    # 2) se elige «Tutor» en Ajustes → General
    pg.keyboard.press("ControlOrMeta+,")
    pg.wait_for_timeout(500)
    pg.locator("button", has_text="General").first.click()
    pg.get_by_role("button", name="Tutor", exact=True).click()
    assert pg.evaluate("localStorage.getItem('andromeda_response_style')").strip('"') == "tutor"
    pg.screenshot(path=str(OUT / "style-1.png"))
    # 3) «Personalizado» muestra el cuadro de texto y lo recuerda
    pg.get_by_role("button", name="Custom", exact=True).click()
    pg.locator("textarea[maxlength='600']").fill("responde como un pirata")
    assert pg.evaluate("localStorage.getItem('andromeda_style_custom')").strip('"') == "responde como un pirata"
    pg.reload()
    pg.wait_for_timeout(1200)
    assert pg.evaluate("localStorage.getItem('andromeda_response_style')").strip('"') == "custom"
    print("errs", errs)
    assert not errs, errs
