"""MLOps fase 3: GPU en vivo con un nvidia-smi falso en el PATH.
Uso: python hardware_flow.py <puerto> <ws> <capturas> [sin-gpu]"""
import pathlib
import sys

from playwright.sync_api import expect, sync_playwright

PORT, OUT = sys.argv[1], pathlib.Path(sys.argv[3])
NOGPU = len(sys.argv) > 4
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1400, "height": 1000})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)      # el arranque deja hecho el onboarding (harness.stack)
    pg.get_by_role("button", name="Analytics").click()
    pg.get_by_role("tab", name="System", exact=True).click()
    live = pg.get_by_role("region", name="Live GPU")
    if NOGPU:                                                  # sin GPU medible no se enseña un cuadro vacío
        expect(pg.locator(".an-body")).to_contain_text("RAM")
        expect(live).to_have_count(0)
        expect(pg.locator(".mx-board")).to_have_count(0)
    else:
        expect(live).to_be_visible()
        expect(live).to_contain_text("RTX 5070 Ti")
        expect(live).to_contain_text("6.0 / 15.9 GB")
        expect(live).to_contain_text("61 °C")
        expect(live).to_contain_text("148 W")
        # 37,7 % de VRAM: estado normal con marca de forma
        expect(live.locator(".hw-card").first).to_contain_text("●")
        pg.wait_for_timeout(1000)
        # la gráfica histórica ya tiene al menos un punto (la lectura en vivo la guardó)
        card = pg.get_by_role("region", name="VRAM used")
        expect(card).to_be_visible()
        expect(card.locator(".mx-value")).to_contain_text("38 %")      # el historial se recarga tras la primera muestra
    pg.screenshot(path=str(OUT / ("hw-nogpu.png" if NOGPU else "hw-1.png")), full_page=True)
    print("errs", errs)
    assert not errs, errs
