"""Analíticas: resumen, widgets con datos sembrados, menú de cada cuadro (tabla, umbrales, ocultar) y cambio de periodo.
Uso: python metrics_flow.py <puerto> <carpeta_workspace> <carpeta_capturas>"""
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
    # Resumen: cifras del periodo sin preguntas ni textos de relleno
    fig = pg.locator(".an-body")
    expect(fig).to_contain_text("50.0 tok/s")                 # 100 tokens / 2 s sembrados
    assert "?" not in fig.inner_text(), fig.inner_text()
    # Cada cifra elige lo que dibuja el gráfico
    cifras = pg.get_by_role("group", name="Activity")
    expect(cifras.locator("[aria-pressed=true]")).to_contain_text("Responses")
    cifras.get_by_role("button", name="Speed").click()
    expect(pg.locator(".an-plot .tc")).to_have_attribute("aria-label", "Speed: 50.0 tok/s")
    pg.screenshot(path=str(OUT / "mx-0-resumen.png"))
    # Informe del periodo: el botón está en todas las secciones y descarga un archivo de verdad
    firmas = {"PDF": b"%PDF", "Word": b"PK", "Excel": b"PK"}
    for tab, (formato, firma) in zip(("Recap", "Memory", "System"), firmas.items(), strict=True):
        pg.get_by_role("tab", name=tab).click()
        pg.get_by_role("button", name="Export", exact=True).click()
        with pg.expect_download() as d:
            pg.get_by_role("menuitem", name=formato).click()
        ruta = OUT / d.value.suggested_filename
        d.value.save_as(ruta)
        assert ruta.name.startswith("Andromeda_report_") and ruta.read_bytes().startswith(firma), ruta
    pg.get_by_role("tab", name="Performance").click()
    board = pg.locator(".mx-board")

    def card(name):
        return board.get_by_role("region", name=name, exact=True)

    def option(name, item):
        card(name).get_by_role("button", name=f"Options: {name}").click()
        pg.get_by_role("menuitem", name=item).click()

    expect(card("Speed").locator(".mx-value")).to_contain_text("50.0 tok/s")
    assert "?" not in board.inner_text(), board.inner_text()
    pg.screenshot(path=str(OUT / "mx-1-rendimiento.png"))
    # Tabla alternativa accesible
    option("Speed", "View as table")
    expect(card("Speed").get_by_role("columnheader").first).to_be_visible()
    expect(card("Speed").locator("tbody tr").first).to_contain_text("50.0 tok/s")
    option("Speed", "View as chart")
    # Umbrales por widget: validación, estado «mal» y restablecer
    option("Speed", "Thresholds")
    card("Speed").get_by_label("Warn from").fill("10")
    card("Speed").get_by_label("Bad from").fill("20")
    card("Speed").get_by_role("button", name="Save").click()
    expect(card("Speed").get_by_role("alert")).to_contain_text('"Bad" must go beyond "warn"')
    card("Speed").get_by_label("Warn from").fill("100")
    card("Speed").get_by_label("Bad from").fill("60")
    card("Speed").get_by_role("button", name="Save").click()
    expect(card("Speed").locator(".mx-state")).to_have_text("■")                      # 50 tok/s ≤ 60 → mal
    assert pg.evaluate("JSON.parse(localStorage.getItem('andromeda_metrics_thresholds')).tok_per_s.bad") == 60
    option("Speed", "Thresholds")
    card("Speed").get_by_role("button", name="Reset").click()
    expect(card("Speed").locator(".mx-state")).to_have_count(0)                       # en orden: sin marca
    # Ocultar un cuadro se recuerda tras recargar, y se puede recuperar
    option("Speed", "Hide")
    expect(card("Speed")).to_have_count(0)
    pg.reload()
    pg.wait_for_selector("textarea", timeout=20000)
    pg.get_by_role("button", name="Analytics").click()
    pg.get_by_role("tab", name="Performance").click()
    expect(card("Latency p95")).to_be_visible()
    expect(card("Speed")).to_have_count(0)
    pg.get_by_role("button", name="Show hidden (1)").click()
    expect(card("Speed")).to_be_visible()
    # El periodo persiste y vuelve a pedir datos
    rango = pg.get_by_role("group", name="Range")
    with pg.expect_request(lambda r: "/api/metrics/summary" in r.url and "30d" in r.url):
        rango.get_by_role("button", name="30 days").click()
    assert pg.evaluate("localStorage.getItem('andromeda_metrics_range')") == '"30d"'
    expect(rango.locator("[aria-pressed=true]")).to_have_text("30 days")
    # Resumen de texto para lectores de pantalla
    assert "último" in board.locator(".mx-card p.sr-only").first.inner_text()
    print("errs", errs)
    assert not errs, errs
