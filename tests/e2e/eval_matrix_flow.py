"""MLOps fase 5: matriz de evaluación — importar informes, regresión marcada, tabla accesible.
Uso: python eval_matrix_flow.py <puerto> <ws> <capturas>"""
import json
import pathlib
import sys

from playwright.sync_api import expect, sync_playwright

PORT, OUT = sys.argv[1], pathlib.Path(sys.argv[3])


def informe(model, notas):
    return {"model": model, "judge": "j", "results": [{"id": k, "category": k.split("-")[0], "score": v, "latency_ms": 90, "reason": "x"} for k, v in notas.items()]}


with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1400, "height": 1000})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)      # el arranque deja hecho el onboarding (harness.stack)
    pg.get_by_role("button", name="Analytics").click()
    pg.get_by_role("tab", name="Quality", exact=True).click()
    pg.locator(".an-more > summary").click()                   # la matriz vive plegada dentro de Calidad
    m = pg.get_by_role("region", name="Evaluation matrix")
    expect(m).to_be_visible()
    expect(m.get_by_text("No evaluations yet")).to_be_visible()
    # Importar dos informes desde archivos reales (selector de archivos del navegador)
    for name, notas in (("base", {"fact-1": 5, "fact-2": 4, "razon-1": 2}), ("prompt-v2", {"fact-1": 5, "fact-2": 2, "razon-1": 5})):
        f = pathlib.Path(sys.argv[3]) / f"{name}.json"
        f.write_text(json.dumps(informe("m", notas)))
        m.locator("input[type=file]").set_input_files(str(f))
        expect(m.get_by_role("columnheader", name=name)).to_be_visible(timeout=8000)
    expect(m.get_by_text("1 case(s) passed in the previous run and now fail")).to_be_visible()
    fila = m.get_by_role("row", name="fact-2")
    expect(fila.get_by_role("cell").last).to_have_attribute("aria-label", "Fail, score 2 · regression")
    expect(m.get_by_role("row", name="fact-1").get_by_role("cell").first).to_have_attribute("aria-label", "Pass, score 5")
    expect(m.get_by_role("columnheader", name="prompt-v2")).to_contain_text("66.7 %")
    pg.wait_for_timeout(1200)
    pg.screenshot(path=str(OUT / "ev-1.png"), full_page=True)
    # Archivo que no es un informe: aviso, no se sube
    bad = pathlib.Path(sys.argv[3]) / "mal.json"
    bad.write_text('{"x": 1}')
    m.locator("input[type=file]").set_input_files(str(bad))
    expect(m.get_by_text("does not look like an eval/quality_eval.py report").first).to_be_visible()
    # Quitar una ejecución
    m.get_by_role("button", name="Remove base").click()
    expect(m.get_by_role("columnheader", name="base")).to_have_count(0)
    print("errs", errs)
    assert not errs, errs
