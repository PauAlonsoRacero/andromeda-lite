"""Resumen en audio: 🎧 en una respuesta larga → guion de dos locutores → lectura turno a turno (voz del sistema simulada).
Uso: python overview_flow.py <puerto> <carpeta_workspace> <carpeta_capturas>"""
import pathlib
import sys

from playwright.sync_api import sync_playwright

PORT, OUT = sys.argv[1], pathlib.Path(sys.argv[3])
MOCK = """
window.__dichas = [];
const voces = [{name: 'Jorge', lang: 'es-ES', localService: true}, {name: 'Marta', lang: 'es-ES', localService: true}];
window.SpeechSynthesisUtterance = class { constructor(t) { this.text = t; } };
Object.defineProperty(window, 'speechSynthesis', { configurable: true, value: { speaking: false, getVoices: () => voces, pause() {}, resume() {},
  cancel() { clearTimeout(this._t); },
  speak(u) { window.__dichas.push([u.voice && u.voice.name, u.text]); this._t = setTimeout(() => u.onend && u.onend(), 150); } } });
"""


def esperar(n, segundos=20):
    # Sondeo con evaluate(): wait_for_function con texto usa eval y la CSP de la app lo prohíbe (a veces).
    for _ in range(segundos * 10):
        if pg.evaluate("() => window.__dichas.length") >= n:
            return
        pg.wait_for_timeout(100)
    raise AssertionError(f"no se dijeron {n} turnos: {pg.evaluate('() => JSON.stringify(window.__dichas)')}")


with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1400, "height": 860})
    pg.add_init_script(MOCK)
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)      # el arranque deja hecho el onboarding (harness.stack)
    # una respuesta corta no ofrece resumen
    pg.locator("textarea").fill("hola")
    pg.keyboard.press("Enter")
    pg.wait_for_timeout(2500)
    assert pg.get_by_role("button", name="Listen to an audio overview").count() == 0
    # una larga sí
    pg.locator("textarea").fill("explícame la fotosíntesis [[largo]]")
    pg.keyboard.press("Enter")
    btn = pg.get_by_role("button", name="Listen to an audio overview")
    btn.wait_for(timeout=15000)
    btn.click()
    player = pg.locator(".ov-player")
    player.wait_for(timeout=5000)
    esperar(1)
    pg.screenshot(path=str(OUT / "overview-1.png"))
    # los tres turnos se leen en orden y con dos voces distintas
    esperar(3)
    dichas = pg.evaluate("window.__dichas")
    assert [d[0] for d in dichas[:3]] == ["Jorge", "Marta", "Jorge"], dichas
    assert dichas[0][1] == "Hoy hablamos de plantas.", dichas
    player.get_by_text("Finished").wait_for(timeout=10000)
    # cerrar quita el reproductor
    player.get_by_role("button", name="Close").click()
    assert pg.locator(".ov-player").count() == 0
    print("errs", errs)
    assert not errs, errs
