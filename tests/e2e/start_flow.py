"""BOOT-04: Start aparece sin `start_done`/`onboarding_done`, se puede saltar y deja un recordatorio discreto.
Uso: python start_flow.py <puerto> <carpeta_capturas>"""
import json
import pathlib
import re
import sys
import urllib.request

from playwright.sync_api import sync_playwright

PORT, OUT = sys.argv[1], pathlib.Path(sys.argv[2])
OUT.mkdir(parents=True, exist_ok=True)
html = urllib.request.urlopen(f"http://127.0.0.1:{PORT}/", timeout=10).read().decode("utf-8", "replace")
m = re.search(r'andromeda-token[^>]*content="([^"]+)"', html)
H = {"Content-Type": "application/json", **({"X-Andromeda-Token": m.group(1)} if m else {})}
for k in ("onboarding_done", "start_done"):
    try:
        urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{PORT}/api/uistate/{k}", headers=H, method="DELETE"), timeout=10)
    except Exception:  # noqa: BLE001,S110 — puede no existir
        pass
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_context(viewport={"width": 1280, "height": 820}, reduced_motion="reduce").new_page()
    # Reproducir un equipo sin modelos aunque el Mac de pruebas tenga Ollama.
    pg.route("**/api/health/setup", lambda r: r.fulfill(json={"ollama_reachable":False, "installed_models":[], "active_specialists":0}))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector(".start-layer .start-box", timeout=20000)
    pg.wait_for_timeout(500)
    assert pg.locator(".start-steps li").count() == 5
    pg.screenshot(path=str(OUT / "start-hola.png"))
    pg.get_by_role("button", name="Get started").click()
    pg.wait_for_timeout(1200)
    pg.screenshot(path=str(OUT / "start-paso2.png"))
    pg.get_by_role("button", name="Enter anyway").first.click()
    pg.wait_for_selector(".start-reminder", timeout=10000)
    assert pg.locator(".start-layer").count() == 0
    pg.screenshot(path=str(OUT / "start-saltado.png"))
    pg.reload()
    pg.wait_for_selector("textarea", timeout=20000)
    pg.wait_for_timeout(600)
    assert pg.locator(".start-layer").count() == 0, "saltar se recuerda"
    print(json.dumps({"ok": True}))
    b.close()
