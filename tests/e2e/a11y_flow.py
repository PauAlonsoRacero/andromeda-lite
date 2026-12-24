"""QA-06: accesibilidad por pantalla × diseño × tema, flujos de teclado y emulaciones de reduced-motion / forced-colors.
Uso: python a11y_flow.py <puerto> <axe.min.js> <informe.json>. Escribe la lista de filas de scripts/a11y_report.py."""
import json
import pathlib
import sys

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
from a11y_report import fila  # noqa: E402

PORT, AXE, SALIDA = sys.argv[1], pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
DISENOS = ("1.0", "1.1", "1.2")
TEMAS = ("dark", "light")
SOLO = set(filter(None, __import__('os').environ.get('A11Y_ONLY', '').split(',')))   # depuración: p. ej. A11Y_ONLY=1.2-light
JS_AXE = """async (sel) => { const r = await axe.run(sel ? document.querySelector(sel) : document, {resultTypes: ['violations']});
  return r.violations.map(v => ({id: v.id, impact: v.impact, n: v.nodes.length, help: v.help, ej: v.nodes.slice(0,6).map(n => n.target.join(' ') + (n.any[0] && n.any[0].data && n.any[0].data.fgColor ? ' ' + n.any[0].data.fgColor + '/' + n.any[0].data.bgColor + ' ' + n.any[0].data.contrastRatio : ''))})) }"""
filas = []


def axe(pg, selector=None, sin_contraste=False):
    pg.wait_for_function("() => document.getAnimations().every(a => a.effect?.getComputedTiming().iterations === Infinity || a.playState !== 'running')", timeout=8000)
    if not pg.evaluate("typeof axe !== 'undefined'"):
        pg.add_script_tag(path=str(AXE))
    return pg.evaluate(JS_AXE.replace("{resultTypes: ['violations']}", "{resultTypes: ['violations'], rules: {'color-contrast': {enabled: false}}}") if sin_contraste else JS_AXE, selector)


def abrir(b, design, tema, **ctx_kw):
    ctx = b.new_context(viewport={"width": 1280, "height": 800}, bypass_csp=True, locale="en-US", **ctx_kw)
    pg = ctx.new_page()
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.evaluate("([d, t]) => { localStorage.setItem('andromeda_design', JSON.stringify(d)); localStorage.setItem('andromeda_theme', JSON.stringify(t)); localStorage.setItem('andromeda_lang', JSON.stringify('en')) }", [design, tema])
    pg.reload()
    pg.wait_for_selector("textarea", timeout=20000)
    pg.wait_for_timeout(600)
    return ctx, pg


def foco_visible(pg, n=14):
    """Tab n veces: cada elemento enfocado debe tener indicador (outline o sombra) y el foco no puede quedar en <body> a mitad de recorrido."""
    res, vistos = [], set()
    pg.evaluate("document.activeElement && document.activeElement.blur()")
    for i in range(n):
        pg.keyboard.press("Tab")
        info = pg.evaluate("""() => { const e = document.activeElement; if (!e || e === document.body) return null; const s = getComputedStyle(e);
          return {id: e.tagName + '.' + (e.className && e.className.baseVal === undefined ? String(e.className).split(' ')[0] : '') , outline: s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) > 0, sombra: s.boxShadow !== 'none'} }""")
        res.append(info)
        if info:
            vistos.add(info["id"])
    return res, vistos


for design in DISENOS:
    for tema in TEMAS:
        with sync_playwright() as p:
            b = p.chromium.launch()
            ctx, pg = abrir(b, design, tema)
            nombre = f"{design}-{tema}"
            if SOLO and nombre not in SOLO:
                ctx.close(); b.close(); continue
            filas.append(fila(f"chat · {nombre}", "normal", axe(pg)))
            pg.keyboard.press("ControlOrMeta+k")
            pg.wait_for_selector(".pal", timeout=5000)
            filas.append(fila(f"paleta · {nombre}", "normal", axe(pg, ".pal")))
            pg.keyboard.press("Escape")
            pg.wait_for_selector(".pal", state="detached", timeout=5000)
            pg.get_by_role("button", name="Settings").first.click()
            pg.wait_for_timeout(500)
            for sec in ("Memory", "Storage", "Privacy and security", "Appearance"):
                pg.get_by_role("button", name=sec, exact=True).click()
                pg.wait_for_timeout(700)
                filas.append(fila(f"ajustes-{sec.lower()} · {nombre}", "normal", axe(pg)))
            ctx.close(); b.close()

# Flujos de teclado (en 1.2 oscuro, el diseño por defecto) y emulaciones
with sync_playwright() as p:
    b = p.chromium.launch()
    ctx, pg = abrir(b, "1.2", "dark")
    tk = []
    pos, _ = foco_visible(pg)
    tk.append({"flujo": "tab-recorre-controles", "ok": sum(1 for x in pos if x) >= 8, "detalle": f"{sum(1 for x in pos if x)}/14 con foco"})
    sin = [x["id"] for x in pos if x and not (x["outline"] or x["sombra"])]
    tk.append({"flujo": "foco-visible", "ok": not sin, "detalle": f"sin indicador: {sin}"})
    pg.keyboard.press("ControlOrMeta+k")
    try:
        pg.wait_for_selector(".pal", timeout=5000)
    except Exception:  # noqa: BLE001
        pass
    ok = pg.locator(".pal").count() == 1
    pg.keyboard.press("Escape")
    try:
        pg.wait_for_selector(".pal", state="detached", timeout=3000)
    except Exception:  # noqa: BLE001
        pass
    tk.append({"flujo": "paleta-abre-y-escape-cierra", "ok": ok and pg.locator(".pal").count() == 0, "detalle": ""})
    pg.locator(".pal-overlay").count() and pg.locator(".pal-overlay").first.click(position={"x": 2, "y": 2})   # que un fallo anterior no tape lo siguiente
    pg.get_by_role("button", name="Settings").first.click()
    pg.wait_for_timeout(500)
    abierto = pg.get_by_role("button", name="Appearance", exact=True).count() > 0
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(400)
    tk.append({"flujo": "ajustes-abre-y-escape-cierra", "ok": abierto and pg.get_by_role("button", name="Appearance", exact=True).count() == 0, "detalle": ""})
    filas.append(fila("teclado · 1.2-dark", "normal", [], tk))
    ctx.close()
    # reduced-motion: ninguna animación finita debe quedar en marcha tras cargar
    ctx, pg = abrir(b, "1.2", "dark", reduced_motion="reduce")
    movimiento = pg.evaluate("() => matchMedia('(prefers-reduced-motion: reduce)').matches")
    activas = pg.evaluate("() => document.getAnimations().filter(a => a.playState === 'running' && a.effect?.getComputedTiming().iterations !== Infinity).length")
    inf = pg.evaluate("() => document.getAnimations().filter(a => a.playState === 'running' && a.effect?.getComputedTiming().iterations === Infinity).length")
    tk = [{"flujo": "reduced-motion-emulado", "ok": movimiento, "detalle": ""},
          {"flujo": "reduced-motion-sin-animaciones-finitas", "ok": activas == 0, "detalle": f"{activas} animaciones finitas en marcha"},
          {"flujo": "reduced-motion-sin-bucles-infinitos", "ok": inf == 0, "detalle": f"{inf} bucles infinitos en marcha"}]
    filas.append(fila("chat · 1.2-dark", "reduced-motion", axe(pg), tk))
    ctx.close()
    # forced-colors: Chromium lo emula; axe no mide contraste ahí, así que se comprueba el foco por contorno (las sombras desaparecen)
    for design in DISENOS:
        ctx, pg = abrir(b, design, "dark", forced_colors="active")
        activo = pg.evaluate("() => matchMedia('(forced-colors: active)').matches")
        pos, _ = foco_visible(pg)
        sin = sorted({x["id"] for x in pos if x and not x["outline"]})
        tk = [{"flujo": "forced-colors-emulado", "ok": activo, "detalle": ""},
              {"flujo": "forced-colors-foco-con-contorno", "ok": not sin, "detalle": f"sin contorno: {sin}"}]
        filas.append(fila(f"chat · {design}-dark", "forced-colors", axe(pg, sin_contraste=True), tk))   # axe no evalúa contraste con colores de sistema
        ctx.close()
    b.close()
SALIDA.write_text(json.dumps(filas, ensure_ascii=False, indent=1), encoding="utf-8")
print("filas:", len(filas))
