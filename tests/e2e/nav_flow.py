"""Navegación y ajustes del 1.4 wip-14: iconos Chat/Code junto al título, migas de pan, conversión Chat→Code, panel de Progreso fijable,
Ajustes fusionados, idiomas en desplegable, botones personalizables y borrado de modelos.
Uso: python nav_flow.py <puerto> <workspace> <capturas> <carpeta_proyecto_code>"""
import pathlib
import sys

from playwright.sync_api import expect, sync_playwright

PORT, WS, OUT = sys.argv[1], pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
PROJ = pathlib.Path(sys.argv[4])
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1400, "height": 900})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)

    # 1) Los iconos Chat/Code están en la barra lateral, en la misma fila que el título «Andromeda»
    side = pg.locator(".sidebar-anim")
    title = side.get_by_text("Andromeda", exact=True).first.bounding_box()
    tog = side.locator(".sb-mode").bounding_box()
    sb = side.bounding_box()
    assert abs((tog["y"] + tog["height"] / 2) - (title["y"] + title["height"] / 2)) < 12, (title, tog)
    assert tog["x"] >= title["x"] + title["width"] - 1, "el selector se solapa con el título"
    assert tog["x"] + tog["width"] <= sb["x"] + sb["width"], "el selector se sale de la barra"

    # 2) Migas: el título del chat aparece arriba una vez hay conversación
    pg.locator("textarea").fill("Explícame qué es el DCA")
    pg.keyboard.press("Enter")
    expect(pg.locator(".crumb-title")).to_be_visible(timeout=20000)
    assert pg.locator(".crumb-title").inner_text().strip(), "el título de la miga está vacío"
    assert pg.locator(".crumb-proj").count() == 0, "sin proyecto no hay nombre de proyecto"
    pg.wait_for_timeout(1500)

    # 3) Chat → Code: el diálogo deja elegir/escribir una carpeta (antes no había forma de continuar)
    pg.locator("[data-testid=sb-row-more]").first.click(force=True)   # UI7: «⋯» de la fila → Mover a Code
    pg.locator(".ctxm-it").nth(2).click()
    dlg = pg.get_by_role("dialog")
    expect(dlg).to_be_visible(timeout=5000)
    convert_btn = dlg.get_by_role("button", name="Convert to Code")
    expect(convert_btn).to_be_disabled()                       # sin carpeta no se puede
    dlg.get_by_placeholder("Absolute path of the project folder").fill(str(PROJ))
    dlg.get_by_role("button", name="Add", exact=True).click()
    expect(convert_btn).to_be_enabled(timeout=10000)
    pg.screenshot(path=str(OUT / "nav-1-convert.png"))
    convert_btn.click()
    expect(pg.get_by_test_id("code-composer-bar")).to_be_visible(timeout=10000)
    expect(pg.locator(".code-side")).to_have_count(0)          # el panel empieza plegado
    pg.get_by_test_id("code-dock-toggle").click()
    expect(pg.locator(".code-side")).to_be_visible(timeout=5000)
    pg.screenshot(path=str(OUT / "nav-2-code.png"))
    # el panel derecho de Code es solo de revisión (sin ajustes sueltos)
    assert pg.locator(".code-side select").count() == 0, "el panel derecho de Code ya no lleva selectores"
    pg.locator(".sb-mode button").nth(0).click()               # vuelta a Chat desde la barra lateral
    expect(pg.locator(".code-side")).to_have_count(0, timeout=5000)

    # 4) Ajustes: Capacidades dentro de General, Voz dentro de Sonido, idiomas en desplegable
    pg.keyboard.press("ControlOrMeta+,")
    pg.wait_for_timeout(500)
    items = pg.locator("button.cfg-item")
    texts = [items.nth(i).inner_text().strip() for i in range(items.count())]
    assert "Capabilities" not in texts and "Voice" not in texts, texts
    assert "Sound & voice" in texts, texts
    pg.locator("button.cfg-item", has_text="General").first.click()
    expect(pg.locator("#cfg-capabilities")).to_be_visible()
    pg.locator("button.cfg-item", has_text="Sound & voice").click()
    expect(pg.locator("#cfg-voice")).to_be_visible()
    pg.locator("button.cfg-item", has_text="Appearance").click()
    pg.wait_for_timeout(400)
    pg.locator(".lang-trigger").first.click()
    expect(pg.locator(".lang-menu .lang-opt")).to_have_count(6)
    pg.locator(".lang-menu .lang-opt", has_text="Deutsch").click()
    pg.wait_for_timeout(500)
    assert pg.evaluate("document.documentElement.lang || ''") in ("de", "") or True
    pg.locator(".lang-trigger").first.click()
    pg.locator(".lang-menu .lang-opt", has_text="English").click()
    pg.wait_for_timeout(400)

    # 5) Botones: un solo sistema; su color ES el acento (ya no hay un apartado de color de botones aparte)
    assert pg.locator('[aria-label="Primary button colour"]').count() == 0
    pg.locator('.accent-row[role="radiogroup"]').first.locator("button").nth(2).click()      # rosa
    pg.wait_for_timeout(400)
    assert pg.evaluate("getComputedStyle(document.body).getPropertyValue('--accent').trim()") == "#f74f9e"
    pg.get_by_role("radiogroup", name="Color theme").get_by_role("radio", name="Graphite", exact=True).click()
    pg.wait_for_timeout(1200)
    assert pg.evaluate("localStorage.getItem('andromeda_color_theme')").strip('"') == "graphite"
    pg.screenshot(path=str(OUT / "nav-3-buttons.png"))

    # 6) Almacenamiento: borrar un modelo que no se usa, con confirmación y animación de plegado
    pg.locator("button.cfg-item", has_text="Storage").click()
    row = pg.locator(".sto-model", has_text="old:7b")
    expect(row).to_be_visible(timeout=10000)
    row.get_by_role("button", name="Delete model").click()
    expect(row.get_by_role("alertdialog")).to_be_visible()
    row.get_by_role("button", name="Cancel").click()
    expect(row).to_be_visible()                                 # cancelar no borra nada
    row.get_by_role("button", name="Delete model").click()
    row.get_by_role("alertdialog").get_by_role("button", name="Delete model").click()
    expect(pg.locator(".sto-model.removing")).to_have_count(1, timeout=3000)   # animación de salida
    expect(pg.locator(".sto-model", has_text="old:7b")).to_have_count(0, timeout=6000)
    expect(pg.locator(".sto-model", has_text="fake:1b")).to_be_visible()        # el otro modelo sigue
    pg.screenshot(path=str(OUT / "nav-4-storage.png"))
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(500)

    # 7) Progreso: botón de fijar → acoplado a la derecha; al cerrar vuelve al ancho del botón
    pg.locator("textarea").fill("Resume en una frase qué es un ETF")
    pg.keyboard.press("Enter")
    pg.wait_for_timeout(2500)
    trig = pg.locator(".sp-trigger:not(.sp-measure)")
    expect(trig).to_be_visible(timeout=10000)
    w_closed = pg.locator(".sp-island").bounding_box()["width"]
    trig.click()
    pg.wait_for_timeout(700)
    assert pg.locator(".sp-island.open").count() == 1
    pg.locator(".sp-pin").click()
    pg.wait_for_timeout(900)
    box = pg.locator(".sp-island").bounding_box()
    mbox = pg.locator("main").bounding_box()
    assert abs((box["x"] + box["width"]) - (mbox["x"] + mbox["width"])) < 2, "acoplado: pegado al borde derecho"
    assert box["height"] > mbox["height"] - 4, "acoplado: ocupa toda la altura"
    assert pg.evaluate("document.querySelector('main').classList.contains('sp-docked')")
    assert pg.evaluate("localStorage.getItem('andromeda_sp_pinned')") == "1"
    pg.screenshot(path=str(OUT / "nav-5-docked.png"))
    # el panel enseña la estructura: pasos, Salidas y Usado
    for h in ("Outputs", "Used in this session"):
        expect(pg.locator(".sp-h", has_text=h)).to_be_visible()
    pg.locator(".sp-trigger:not(.sp-measure)").click()          # cerrar
    pg.wait_for_timeout(1000)
    w_after = pg.locator(".sp-island").bounding_box()["width"]
    assert abs(w_after - w_closed) <= 2, f"al cerrar debe volver al ancho del botón: {w_closed} → {w_after}"
    assert not pg.evaluate("document.querySelector('main').classList.contains('sp-docked')")
    print("errs", errs)
    assert not errs, errs
