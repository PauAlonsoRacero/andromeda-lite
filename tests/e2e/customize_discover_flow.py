"""UI-02: Personalizar abre en Descubrir, sin pedir el directorio al abrir; categorías al final y con skills + plugins;
directorio por páginas. Uso: python customize_discover_flow.py <puerto> <carpeta_capturas>"""
import pathlib
import sys

from playwright.sync_api import sync_playwright

PORT, OUT = sys.argv[1], pathlib.Path(sys.argv[2])
OUT.mkdir(parents=True, exist_ok=True)

with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_context(viewport={"width": 1300, "height": 900}).new_page()
    urls = []
    pg.on("request", lambda r: urls.append(r.url))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)
    pg.get_by_role("button", name="Mods").first.click()
    pg.wait_for_selector(".cust-card", timeout=10000)
    # 1) abre en Descubrir y no pide el directorio de terceros hasta que hace falta
    assert pg.get_by_role("tab", name="All", exact=True).get_attribute("aria-selected") == "true"
    assert pg.locator(".mods15 section").count() == 5
    assert not [u for u in urls if "/api/plugins/directory" in u], "el directorio no se pide al abrir"
    # 2) en Plugins: las categorías van DESPUÉS de las tarjetas y el directorio se pinta por páginas
    pg.get_by_role("tab", name="Plugins").click()
    pg.wait_for_selector(".cat-grid", timeout=10000)
    assert any("/api/plugins/directory" in u for u in urls)
    orden = pg.evaluate("() => { const g = document.querySelector('.cat-grid'), c = document.querySelector('.cust-grid'); return !!(c.compareDocumentPosition(g) & Node.DOCUMENT_POSITION_FOLLOWING) }")
    assert orden, "las categorías van al final"
    pg.wait_for_timeout(300)
    more = pg.locator(".cust-more")
    if more.count():
        n0 = pg.locator(".cust-card").count()
        more.click()
        pg.wait_for_timeout(200)
        assert n0 < pg.locator(".cust-card").count() <= n0 + 48
    assert pg.locator(".cust-card").count() <= 130
    # 3) una categoría con skills muestra plugins Y skills
    vistos = False
    for i in range(pg.locator(".cat-tile").count()):
        pg.locator(".cat-tile").nth(i).click()
        pg.wait_for_timeout(150)
        if pg.get_by_text("Skills in this category").count():
            vistos = True
            assert pg.locator(".cust-grid").count() >= 2
            pg.screenshot(path=str(OUT / "categoria.png"))
            break
    assert vistos, "alguna categoría debe mostrar también sus skills"
    # 4) la misma categoría filtra la pestaña Skills
    pg.get_by_role("tab", name="Skills").click()
    pg.wait_for_selector(".cust-card", timeout=5000)
    assert pg.locator(".cat-tile.on").count() == 1
    b.close()
print("ok")
