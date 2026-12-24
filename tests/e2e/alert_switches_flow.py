"""Interruptores de avisos (1.2): «Errores», «Low VRAM» y «Ollama disconnected» avisan una vez, y apagados no avisan.
Uso: python alert_switches_flow.py <puerto> <carpeta_workspace> <carpeta_capturas>"""
import json
import pathlib
import sys

from playwright.sync_api import expect, sync_playwright

PORT, OUT = sys.argv[1], pathlib.Path(sys.argv[3])
estado = {"reachable": True, "alerts": []}
LOST, LOW, FAILED = "Lost the connection to Ollama", "Not much memory left for models", "A response failed"


def muestra(route):
    route.fulfill(content_type="application/json", body=json.dumps(
        {"sample": {"alerts": estado["alerts"], "mem": {}, "gpus": []}, "ollama": {"reachable": estado["reachable"], "models": []}}))


with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1300, "height": 900}, locale="en-US")
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.clock.install()
    pg.route("**/api/system/sample*", muestra)
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)
    pg.wait_for_timeout(800)
    vistos = pg.locator(".notice13")

    def lecturas(n):
        for _ in range(n):
            with pg.expect_response("**/api/system/sample*"):
                pg.clock.fast_forward(31_000)
            pg.wait_for_timeout(150)

    # Se cae Ollama: un aviso, y ninguno más mientras siga caído
    lecturas(2)                                      # solo se avisa si antes se vio conectado: esa lectura buena tiene que haber llegado
    estado["reachable"] = False
    lecturas(2)
    expect(vistos.filter(has_text=LOST)).to_have_count(1)
    pg.screenshot(path=str(OUT / "aviso-ollama.png"))
    pg.clock.fast_forward(5_000)
    expect(vistos).to_have_count(0)
    lecturas(3)
    expect(vistos).to_have_count(0)
    # Poca memoria
    estado.update(reachable=True, alerts=[{"code": "memory_pressure_critical"}])
    lecturas(2)
    expect(vistos.filter(has_text=LOW)).to_have_count(1)
    pg.clock.fast_forward(5_000)
    estado["alerts"] = []

    # Una respuesta que falla mientras miras otra página
    def falla_fuera_del_chat():
        pendiente = []
        pg.route("**/api/chat", lambda r: pendiente.append(r))
        pg.evaluate("window.dispatchEvent(new CustomEvent('andromeda:go-tab', {detail: 'chat'}))")
        pg.locator("textarea[data-composer]").fill("hola")
        pg.locator("textarea[data-composer]").press("Enter")
        for _ in range(100):
            if pendiente:
                break
            pg.wait_for_timeout(50)
        assert pendiente, "el mensaje no llegó a enviarse"
        pg.get_by_role("button", name="Analytics").click()
        pendiente[0].fulfill(status=500, content_type="application/json", body='{"detail": "x"}')
        pg.wait_for_timeout(600)
        pg.unroute("**/api/chat")

    falla_fuera_del_chat()
    expect(vistos.filter(has_text=FAILED)).to_have_count(1)
    pg.clock.fast_forward(70_000)
    expect(vistos).to_have_count(0)

    # Apagados: nada, y siguen apagados al volver a abrir (con el almacén del navegador vacío, como en la app de escritorio)
    pg.keyboard.press("ControlOrMeta+,")
    for nombre in ("Errors", "Low VRAM", "Ollama disconnected"):
        pg.get_by_role("switch", name=nombre).click()
    pg.clock.fast_forward(1_000)
    pg.wait_for_timeout(500)
    pg.evaluate("localStorage.clear(); sessionStorage.clear()")
    pg.reload()
    pg.wait_for_selector("textarea", timeout=20000)
    pg.wait_for_function("() => localStorage.getItem('andromeda_alert_prefs')", timeout=10000)      # llega del disco al arrancar
    assert pg.evaluate("JSON.parse(localStorage.getItem('andromeda_alert_prefs')).onError") is False
    pedidas = []
    pg.on("request", lambda r: pedidas.append(r.url) if "/api/system/sample" in r.url else None)
    estado.update(reachable=False, alerts=[{"code": "vram_high"}])
    pg.clock.fast_forward(31_000)
    pg.wait_for_timeout(200)
    pg.clock.fast_forward(31_000)
    falla_fuera_del_chat()
    expect(vistos).to_have_count(0)
    assert not pedidas, "con los dos avisos apagados no se mide nada"
    print("errs", errs)
    assert not errs, errs
