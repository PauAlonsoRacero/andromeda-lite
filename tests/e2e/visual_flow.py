"""QA-05: capturas de la app real con animaciones congeladas. Uso: python visual_flow.py <puerto> <carpeta_salida>
Pantallas: chat, ajustes → Apariencia, paleta de comandos. Combos: diseños 1.0/1.1/1.2 × oscuro/claro + 1.2 oscuro en incógnito."""
import pathlib
import sys

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
from visual_regression import COMBOS, FREEZE_CSS, VIEWPORT, combo_name  # noqa: E402

PORT, OUT = sys.argv[1], pathlib.Path(sys.argv[2])


def shot(pg, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    pg.evaluate("document.fonts.ready")
    pg.wait_for_timeout(300)
    pg.screenshot(path=str(path), animations="disabled", caret="hide")


with sync_playwright() as p:
    b = p.chromium.launch()
    for design, theme, inc in COMBOS:
        ctx = b.new_context(viewport=VIEWPORT, device_scale_factor=1, reduced_motion="reduce", locale="en-US", timezone_id="UTC")
        pg = ctx.new_page()
        pg.goto(f"http://127.0.0.1:{PORT}/")
        pg.evaluate("([d, t]) => { localStorage.setItem('andromeda_design', JSON.stringify(d)); localStorage.setItem('andromeda_theme', JSON.stringify(t)); localStorage.setItem('andromeda_lang', JSON.stringify('en')) }", [design, theme])
        pg.reload()
        pg.wait_for_selector("textarea", timeout=20000)
        pg.add_style_tag(content=FREEZE_CSS)
        if inc:
            pg.locator("[data-incognito-toggle]").first.click()
        pg.wait_for_timeout(600)
        d = OUT / combo_name(design, theme, inc)
        shot(pg, d / "chat.png")
        pg.keyboard.press("ControlOrMeta+k")
        pg.wait_for_selector(".pal", timeout=5000)
        shot(pg, d / "paleta.png")
        pg.keyboard.press("Escape")
        pg.get_by_role("button", name="Settings").first.click()
        pg.wait_for_timeout(500)
        pg.get_by_role("button", name="Appearance", exact=True).click()
        pg.wait_for_timeout(700)
        shot(pg, d / "ajustes-apariencia.png")
        ctx.close()
    b.close()
print("ok")
