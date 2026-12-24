"""MLOps fase 2: cascada de un turno del agente y barras por herramienta, con datos sembrados.
Uso: python agent_waterfall_flow.py <puerto> <carpeta_workspace> <carpeta_capturas>"""
import pathlib
import sys

from playwright.sync_api import expect, sync_playwright

PORT, OUT = sys.argv[1], pathlib.Path(sys.argv[3])
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1400, "height": 1000})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)      # el arranque deja hecho el onboarding (harness.stack)
    pg.get_by_role("button", name="Analytics").click()
    pg.get_by_role("tab", name="Agent", exact=True).click()
    wf = pg.get_by_role("region", name="Agent waterfall")
    expect(wf).to_be_visible()
    rows = wf.locator(".wf-row")
    expect(rows).to_have_count(5)
    expect(rows.nth(2)).to_contain_text("run_command")
    expect(rows.nth(2)).to_have_attribute("aria-label", "Tool run_command, starts at 800 ms, lasts 300 ms, error")
    expect(rows.nth(3)).to_have_attribute("aria-label", "Tool write_file, starts at 1.1 s, lasts 0 ms, denied")
    expect(wf.locator(".wf-sum")).to_contain_text("1 with errors")
    # La barra del error es roja y lleva marca de forma, no solo color
    expect(rows.nth(2).locator(".wf-ms")).to_contain_text("■")
    expect(rows.nth(3).locator(".wf-ms")).to_contain_text("◇")
    # Alternativa en tabla
    wf.get_by_role("button", name="View as table").click()
    expect(wf.locator("tbody tr")).to_have_count(5)
    wf.get_by_role("button", name="View as chart").click()
    # Barras por herramienta: read_file 2 llamadas, run_command 1 con 100 % de error
    tb = pg.get_by_role("region", name="Agent tools")
    expect(tb.locator("tbody tr")).to_have_count(3)
    expect(tb.locator("tbody tr").first.get_by_role("rowheader")).to_have_text("read_file")
    expect(tb.locator("tbody tr", has_text="run_command")).to_contain_text("100%")
    pg.wait_for_timeout(900)
    widths = pg.evaluate("[...document.querySelectorAll('.wf-bar')].map(b => b.getBoundingClientRect().width)")
    assert len(widths) == 5 and all(w > 2 for w in widths), widths   # las barras se ven (no quedan en scaleX(0))
    pg.screenshot(path=str(OUT / "wf-1-agent.png"), full_page=True)
    print("errs", errs)
    assert not errs, errs
