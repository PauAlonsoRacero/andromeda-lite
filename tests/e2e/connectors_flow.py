"""UI-01: conectores con logo local y estado, CLI a un clic. Uso: python connectors_flow.py <puerto> <carpeta_capturas>"""
import pathlib
import sys

from playwright.sync_api import sync_playwright

PORT, OUT = sys.argv[1], pathlib.Path(sys.argv[2])
OUT.mkdir(parents=True, exist_ok=True)

with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_context(viewport={"width": 1300, "height": 900}).new_page()
    externas = []
    pg.on("request", lambda r: externas.append(r.url) if not r.url.startswith(("http://127.0.0.1", "data:", "blob:")) else None)
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)
    pg.get_by_role("button", name="Mods").first.click()
    pg.get_by_role("tab", name="Connectors").click()
    pg.get_by_role("tab", name="Discover").click()
    pg.wait_for_selector(".cust-card", timeout=10000)
    tarjetas = pg.locator(".cust-card")
    n = tarjetas.count()
    assert n >= 25, n
    # cada conector tiene logo (svg local o monograma) y un punto de estado con nombre accesible
    assert pg.locator(".cust-card .cust-ico svg.brand-svg, .cust-card .cust-ico .brand-mono").count() == n
    assert pg.locator(".cust-card .st-dot[aria-label]").count() == n
    assert pg.locator(".cust-card svg.brand-svg").count() >= 20
    pg.screenshot(path=str(OUT / "conectores-mcp.png"))
    # CLI: pestaña visible con recuento, a un clic
    cli = pg.locator("#ctab-cli")
    assert cli.is_visible() and cli.locator(".cust-count").inner_text().strip().isdigit()
    cli.click()
    pg.wait_for_selector(".cust-cli-glyph, .cust-card", timeout=10000)
    assert pg.locator("#ctab-cli").get_attribute("aria-selected") == "true"
    assert pg.locator(".cust-card .cust-ico svg.brand-svg, .cust-card .cust-ico .brand-mono").count() >= 8
    pg.screenshot(path=str(OUT / "conectores-cli.png"))
    assert not externas, externas   # ningún logo ni recurso sale a la red
    b.close()
print("ok")
