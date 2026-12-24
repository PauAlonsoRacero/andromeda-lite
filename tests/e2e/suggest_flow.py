"""Sugerencias de seguimiento: apagadas por defecto; con el ajuste activo aparecen bajo la respuesta y al pulsarlas se envían.
Uso: python suggest_flow.py <puerto> <carpeta_workspace> <carpeta_capturas>"""
import json
import pathlib
import sys

from playwright.sync_api import sync_playwright

PORT, OUT = sys.argv[1], pathlib.Path(sys.argv[3])
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1400, "height": 860})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    chats, suggests = [], []
    pg.on("request", lambda r: chats.append(r.post_data) if r.method == "POST" and r.url.endswith("/api/chat") else None)      # /api/chat/intent no es un turno
    pg.on("request", lambda r: suggests.append(r.url) if r.method == "POST" and "/api/suggest" in r.url else None)
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)      # el arranque deja hecho el onboarding (harness.stack)
    # 1) por defecto: ni botones ni llamada al modelo
    pg.locator("textarea").fill("hola")
    pg.keyboard.press("Enter")
    pg.wait_for_timeout(2500)
    assert not suggests and pg.locator(".sug-chip").count() == 0
    # 2) se activa en Ajustes → General
    pg.keyboard.press("ControlOrMeta+,")
    pg.wait_for_timeout(500)
    pg.locator("button", has_text="General").first.click()
    pg.get_by_role("switch", name="Follow-up suggestions").click()
    assert pg.evaluate("localStorage.getItem('andromeda_follow_ups')") == "true"
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(500)
    # 3) nueva respuesta → aparecen los botones
    pg.locator("textarea").fill("otra pregunta")
    pg.keyboard.press("Enter")
    
    pg.locator(".sug-chip").first.wait_for(timeout=20000)
    assert len(suggests) == 1, suggests
    pg.screenshot(path=str(OUT / "suggest-1.png"))
    # 4) pulsar una la envía como mensaje y retira los botones
    texto = pg.locator(".sug-chip").first.inner_text()
    n = len(chats)
    pg.locator(".sug-chip").first.click()
    pg.wait_for_timeout(1500)
    assert len(chats) == n + 1 and texto in json.loads(chats[-1])["prompt"], (texto, chats[-1][:200])
    print("errs", errs)
    assert not errs, errs
