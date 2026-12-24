"""Render a 1080p / 2K / 4K (con y sin escalado del sistema) y en los 10 estilos de fondo.
Uso: python resolution_flow.py <puerto> <carpeta_workspace> <carpeta_capturas>"""
import pathlib
import sys

from playwright.sync_api import sync_playwright

PORT, OUT = sys.argv[1], pathlib.Path(sys.argv[3])
# (nombre, viewport CSS, pantalla CSS, dpr, nivel esperado, zoom esperado)
CASOS = [
    ("1080p", (1500, 900), (1920, 1080), 1, "1080p", None),
    ("2k-sin-escala", (2200, 1200), (2560, 1440), 1, "2k", "1.25"),
    ("4k-sin-escala", (3200, 1800), (3840, 2160), 1, "4k", "1.5"),
    ("4k-retina", (1920, 1080), (1920, 1080), 2, "4k", None),
]
with sync_playwright() as p:
    b = p.chromium.launch()
    for nombre, vp, sc, dpr, res, zoom in CASOS:
        ctx = b.new_context(viewport={"width": vp[0], "height": vp[1]}, screen={"width": sc[0], "height": sc[1]}, device_scale_factor=dpr)
        pg = ctx.new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(f"http://127.0.0.1:{PORT}/")
        pg.wait_for_selector("textarea", timeout=20000)      # el arranque deja hecho el onboarding (harness.stack)
        got = pg.evaluate("() => ({res: document.documentElement.dataset.res, q: document.documentElement.dataset.quality, z: document.documentElement.style.zoom || null})")
        assert got["res"] == res, (nombre, got)
        assert got["z"] == zoom, (nombre, got)
        assert got["q"] in ("high", "balanced", "low"), got
        over = pg.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
        assert over <= 1, (nombre, "desborde horizontal", over)
        alto = pg.evaluate("() => [document.documentElement.getBoundingClientRect().height, innerHeight]")
        assert alto[0] <= alto[1] + 2, (nombre, "la app mide más que la ventana (vh con zoom)", alto)
        pg.screenshot(path=str(OUT / f"res-{nombre}.png"))
        assert not errs, (nombre, errs)
        ctx.close()
    # Cada estilo de fondo se pinta sin errores y deja su contenedor en el DOM
    ctx = b.new_context(viewport={"width": 1400, "height": 860})
    pg = ctx.new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_timeout(600)
    for estilo in ("dusk", "relief", "halftone", "ascii", "ink", "aurora", "stars", "waves", "inexistente"):
        pg.evaluate("(s) => localStorage.setItem('andromeda_bg_field', JSON.stringify(s))", estilo)
        pg.reload()
        actual = {"aurora":"dusk","stars":"halftone","waves":"relief","inexistente":"dusk"}.get(estilo, estilo)
        field = pg.locator(f'.a2-static[data-style="{actual}"]')
        field.wait_for(timeout=5000)
        assert field.count() == 1 and field.evaluate("e=>getComputedStyle(e).backgroundImage !== 'none'")
    assert not errs, errs
    ctx.close()
    b.close()
print("ok")
