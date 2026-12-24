"""Temas de color: se eligen en Apariencia y tiñen el fondo en 1.2, claro/oscuro.
Uso: python themes_flow.py <puerto> <carpeta_workspace> <carpeta_capturas>"""
import pathlib
import sys

from playwright.sync_api import expect, sync_playwright

PORT, OUT = sys.argv[1], pathlib.Path(sys.argv[3])
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1400, "height": 860})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)      # el arranque deja hecho el onboarding (harness.stack)
    def settle():
        pg.wait_for_timeout(120)
        pg.wait_for_function("() => !document.documentElement.classList.contains('transmuting')", timeout=8000)
    bg0 = lambda: pg.evaluate("document.body.style.getPropertyValue('--bg-0')")
    pg.keyboard.press("ControlOrMeta+,")
    pg.wait_for_timeout(500)
    pg.locator("button", has_text="Appearance").first.click()
    assert bg0().startswith("hsl("), "el tema por defecto (Andromeda) debe teñir las superficies"
    expect(pg.get_by_role("radio", name="Andromeda", exact=True)).to_have_attribute("aria-checked", "true")
    # Transmutación: cada cambio de tema activa la clase `transmuting` (fundido de colores sobre el DOM vivo, sin View Transitions
    # que congelaban el blur) y la deja limpia al terminar
    pg.evaluate("""() => { window.__vt = 0; window.__vtapi = 0; let was = false;
      const o = document.startViewTransition && document.startViewTransition.bind(document);
      if (o) document.startViewTransition = (cb) => { window.__vtapi++; return o(cb) };
      new MutationObserver(() => { const on = document.documentElement.classList.contains('transmuting'); if (on && !was) window.__vt++; was = on })
        .observe(document.documentElement, { attributes: true, attributeFilter: ['class'] }) }""")
    radios = pg.get_by_role("radiogroup", name="Color theme").get_by_role("radio")
    # QA-01 (v10): se compara con la lista real de temas, no con un número fijo (había 10 y hoy son 11: falló tras añadir «plain»).
    import re as _re
    _fuente = (pathlib.Path(__file__).resolve().parents[2] / "frontend/src/services/colorthemes.js").read_text(encoding="utf-8")
    _n = len(_re.findall(r"^\s*\{ id: '", _fuente.split("export const COLOR_THEMES = [", 1)[1].split("\n]", 1)[0], _re.M))
    assert _n >= 10 and radios.count() == _n, (radios.count(), _n)
    for name in ("Emerald", "Sapphire"):
        pg.get_by_role("radio", name=name, exact=True).click()
        settle()
        assert bg0().startswith("hsl("), bg0()
        expect(pg.get_by_role("radio", name=name, exact=True)).to_have_attribute("aria-checked", "true")
    assert pg.evaluate("window.__vt") >= 2, pg.evaluate("window.__vt")
    assert pg.evaluate("window.__vtapi") == 0, "no debe usar View Transitions: congelan el backdrop-filter"
    pg.wait_for_timeout(1000)
    pg.wait_for_function("() => !document.documentElement.classList.contains('transmuting')", timeout=6000)
    # El tema es un paquete: también fija los focos y se recuerda tras recargar
    assert pg.evaluate("JSON.parse(localStorage.getItem('andromeda_orb_custom'))") is True
    assert pg.evaluate("localStorage.getItem('andromeda_color_theme')").strip('"') == "sapphire"
    pg.screenshot(path=str(OUT / "ct-1-dark-10.png"))
    pg.get_by_role("radio", name="Glacier", exact=True).click()
    # Claro: el tinte cambia a superficies claras
    pg.get_by_role("radio", name="Light", exact=True).or_(pg.get_by_text("Light", exact=True).first).first.click()
    pg.wait_for_function("() => document.body.style.getPropertyValue('--bg-0').split(' ').pop().startsWith('9')", timeout=6000)
    assert "9" in bg0().split()[-1], bg0()   # luminosidad 9x %
    pg.screenshot(path=str(OUT / "ct-2-light-10.png"))
    # La edición 1.2 usa el diseño integrado.
    assert pg.evaluate("document.body.classList.contains('design-12')")
    settle()
    pg.screenshot(path=str(OUT / "ct-3-light-11.png"))
    pg.get_by_text("Dark", exact=True).first.click()
    settle()
    pg.get_by_role("radio", name="Amber", exact=True).click()
    settle()
    pg.screenshot(path=str(OUT / "ct-4-dark-11.png"))
    # Volver al de Andromeda y que sobreviva a una recarga
    pg.get_by_role("radio", name="Andromeda", exact=True).click()
    settle()
    pg.reload(); pg.wait_for_timeout(1200)
    assert pg.evaluate("localStorage.getItem('andromeda_color_theme')").strip('"') == "andromeda"
    assert bg0().startswith("hsl("), bg0()
    print("errs", errs)
    assert not errs, errs
