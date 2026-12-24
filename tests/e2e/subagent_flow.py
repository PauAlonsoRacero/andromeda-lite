"""ECO-07 en Chromium real: el agente invoca un subagente (aprobación + tarjeta del hilo) y el selector de estilos de plugin cambia el prompt.
Uso: python subagent_flow.py <puerto> <capturas>"""
import pathlib
import sys

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from harness import enable_agent  # noqa: E402

PORT, OUT = sys.argv[1], pathlib.Path(sys.argv[2])
OUT.mkdir(parents=True, exist_ok=True)

with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_context(viewport={"width": 1400, "height": 900}, locale="en-US").new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)
    enable_agent(pg)

    # 1) el agente delega: pide aprobación, y el hilo muestra la tarjeta del subagente con su estado
    pg.locator("textarea").fill("[[subagente]] review nota.txt")
    pg.keyboard.press("Enter")
    dlg = pg.get_by_role("alertdialog")
    expect(dlg).to_be_visible(timeout=20000)
    expect(dlg).to_contain_text("explorador")
    pg.screenshot(path=str(OUT / "subagente-aprobacion.png"))
    pg.get_by_test_id("approval-once").click()
    expect(pg.get_by_text("Subagente terminado: nota.txt contiene un saludo.")).to_be_visible(timeout=30000)
    card = pg.get_by_test_id("subagent-card")
    expect(card).to_have_count(1)
    expect(card).to_have_attribute("data-state", "done")
    expect(card).to_contain_text("explorador")
    expect(card).to_contain_text("finished")
    assert "nota.txt dice" not in card.inner_text(), "la tarjeta no debe llevar el resumen del hijo"
    pg.screenshot(path=str(OUT / "subagente-tarjeta.png"))

    # 2) selector de estilos: aparece el del plugin pendiente, se aprueba, se elige y llega al prompt del agente
    pg.evaluate("() => window.dispatchEvent(new CustomEvent('andromeda:open-settings', { detail: 'general' }))")
    box = pg.get_by_test_id("plugin-styles")
    expect(box).to_be_visible(timeout=10000)
    row = box.locator('[data-style-id="plug-compat-demo-breve"]')
    expect(row).to_contain_text("Breve")
    expect(row.get_by_test_id("pst-use")).to_be_disabled()                      # pendiente: no se puede elegir
    row.get_by_test_id("pst-approve").click()
    expect(row.get_by_test_id("pst-use")).to_be_enabled(timeout=10000)
    row.get_by_test_id("pst-use").click()
    expect(row.get_by_test_id("pst-use")).to_have_attribute("aria-pressed", "true")
    row.scroll_into_view_if_needed()
    pg.screenshot(path=str(OUT / "estilos-plugin-ajustes.png"))
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(500)
    expect(pg.get_by_test_id("style-picker")).to_be_visible(timeout=10000)      # hay uno aprobado: el chat ofrece el selector propio
    pg.screenshot(path=str(OUT / "estilos-plugin-chat.png"))
    pg.locator("textarea").fill("[[estilo]] hola")
    pg.keyboard.press("Enter")
    expect(pg.get_by_text("estilo:plugin")).to_be_visible(timeout=30000)
    # elegir «normal» solo en este chat: el siguiente mensaje ya no lleva el estilo del plugin
    pg.get_by_test_id("style-picker").locator("select").select_option("normal")
    pg.locator("textarea").fill("[[estilo]] otra vez")
    pg.keyboard.press("Enter")
    expect(pg.get_by_text("estilo:ninguno")).to_be_visible(timeout=30000)
    assert not errs, errs
    print("OK errores de página:", errs)
    b.close()
