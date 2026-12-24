"""MLOps fase 5: «Copiar como imagen» de un widget (sin portapapeles → descarga PNG).
Uso: python copy_image_flow.py <puerto> <ws> <capturas>"""
import pathlib
import sys

from playwright.sync_api import sync_playwright

PORT, OUT = sys.argv[1], pathlib.Path(sys.argv[3])
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1400, "height": 1000}, accept_downloads=True)
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)      # el arranque deja hecho el onboarding (harness.stack)
    pg.evaluate("() => { delete window.ClipboardItem }")      # fuerza la descarga
    pg.get_by_role("button", name="Analytics").click()
    pg.wait_for_timeout(1500)
    pg.get_by_role("tab", name="Performance").click()
    pg.get_by_role("button", name="Options: Speed").click()
    btn = pg.get_by_role("menuitem", name="Copy as image")
    with pg.expect_download(timeout=15000) as d:
        btn.click()
    path = OUT / d.value.suggested_filename
    d.value.save_as(path)
    data = path.read_bytes()
    print("file", d.value.suggested_filename, len(data))
    assert d.value.suggested_filename.startswith("andromeda-") and d.value.suggested_filename.endswith(".png")
    assert data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) > 1500, len(data)
    print("errs", errs)
    assert not errs, errs
