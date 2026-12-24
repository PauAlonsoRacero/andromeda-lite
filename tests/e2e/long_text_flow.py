"""Texto más largo que la ventana del modelo: se avisa sin enviarlo y se puede editar. Uso: python long_text_flow.py <puerto> <capturas>"""
import pathlib
import re
import sys

from playwright.sync_api import expect, sync_playwright

PORT, OUT = sys.argv[1], pathlib.Path(sys.argv[2])
LARGO = "La planta convierte la luz en energía. " * 1500
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1400, "height": 860})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)
    expect(pg.get_by_role("button", name=re.compile("diagnostics", re.I))).to_have_count(0)
    ta = pg.locator("textarea")
    ta.fill(LARGO)
    pg.keyboard.press("Enter")
    aviso = pg.get_by_role("alert").filter(has_text="too long for this model")
    expect(aviso).to_be_visible(timeout=30000)
    expect(aviso).to_contain_text(re.compile(r"Split it into \d+ messages"))
    pg.screenshot(path=str(OUT / "largo.png"))
    aviso.get_by_role("button", name="Edit and split the text").click()
    assert ta.input_value().strip() == LARGO.strip()
    ta.fill("¿Qué hace la planta?")
    pg.keyboard.press("Enter")
    expect(pg.locator(".cursor")).to_have_count(0, timeout=30000)
    expect(aviso).to_have_count(0)
    assert not errs, errs
