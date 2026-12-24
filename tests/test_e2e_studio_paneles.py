"""1.2 en Chromium: esquema antes de crear, estilo, edición sobre el dibujo real, revisión, y lo nuevo de documentos, hojas y diseño."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent / "e2e"))
from fake_compat import motor as _motor  # noqa: E402

BP = {"env_type": "slides", "title": "Plan 2027", "lang": "es", "sections": [
    {"id": "s1", "layout_id": "hero", "title": "Plan 2027", "subtitle": "Tres tiendas nuevas"},
    {"id": "s2", "layout_id": "kpi_3col", "title": "Cerramos por encima de lo previsto", "kpis": [{"value": "12 %", "label": "Ventas"}, {"value": "61", "label": "Tiendas"}, {"value": "4", "label": "Países"}]},
    {"id": "s3", "layout_id": "quote_full", "quote": "Crecer sin perder el trato de barrio"}]}
CREA = "async([type,title,content])=>(await (await fetch('/api/art',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({type,title,content})})).json()).id"
LEE = "id=>fetch('/api/art/'+id).then(r=>r.json()).then(a=>a.content)"


@pytest.mark.e2e
def test_paneles_y_entornos(tmp_path, monkeypatch):
    from harness import stack
    from playwright.sync_api import expect, sync_playwright
    with _motor() as m:
        monkeypatch.setenv("ANDROMEDA_PROVIDERS_CONFIG", str(m.config(tmp_path / "providers.yaml")))
        monkeypatch.setenv("ANDROMEDA_OLLAMA_BASE_URL", "http://127.0.0.1:9")
        with stack(tmp_path) as (port, ws), sync_playwright() as pw:
            b = pw.chromium.launch()
            p = b.new_page(viewport={"width": 1440, "height": 900}, locale="es-ES")
            p.set_default_timeout(12000)
            errores = []
            p.on("pageerror", lambda e: errores.append(str(e)))
            p.goto(f"http://127.0.0.1:{port}/")
            p.locator("textarea[data-composer]").wait_for()
            p.evaluate("window.dispatchEvent(new CustomEvent('andromeda:go-tab',{detail:'artifacts'}))")

            # 1. Esquema: nada se guarda hasta pulsar «Crear»
            p.get_by_test_id("create-slides").click()
            p.locator("[data-tool=plan-first]").first.click()
            m.cola += [json.dumps(BP)]
            caja = p.locator(".ax-composer textarea").first
            caja.fill("Presenta el plan")
            caja.press("Enter")
            expect(p.locator(".bp-item[data-section]")).to_have_count(3)
            p.locator("[data-section=s3]").drag_to(p.locator("[data-section=s2]"), target_position={"x": 100, "y": 8})
            expect(p.locator(".bp-item[data-section]").nth(1)).to_have_attribute("data-section", "s3")
            p.locator(".ax-top [data-tool=style]").click()
            p.locator("[data-theme-id=executive_dark]").click()
            p.get_by_test_id("blueprint-create").click()
            expect(p.locator(".sl-real-edit")).to_be_visible()

            # 2. Se escribe encima del dibujo que sale en el archivo
            p.locator(".sl-zone[data-field=title]").click()
            p.keyboard.type("Plan 2028")
            p.keyboard.press("Enter")
            expect(p.locator(".sl-zone[data-field=title]")).to_have_text("Editar título: Plan 2028")
            p.locator(".ax-top [data-tool=quality]").click()
            expect(p.get_by_test_id("quality-score")).to_be_visible()

            def abre(tipo, titulo, contenido):
                aid = p.evaluate(CREA, [tipo, titulo, contenido])
                assert aid, tipo
                p.evaluate("id=>window.dispatchEvent(new CustomEvent('andromeda:art-open',{detail:{id}}))", aid)
                expect(p.locator(".ax-title-txt")).to_have_text(titulo)
                return aid

            # 3. Documento: escribir no se come el gráfico ni el recuadro
            g = {"kind": "bar", "categories": ["Q1", "Q2"], "series": [{"name": "Ventas", "values": [1, 2]}]}
            d = abre("docs", "Informe", {"title": "Informe", "blocks": [{"type": "paragraph", "text": "Hola"}, {"type": "callout", "tone": "warning", "text": "Ojo"}, {"type": "chart", "text": "Ventas", "chart": g}]})
            expect(p.locator(".doc-chart img")).to_have_js_property("complete", True)
            assert p.locator(".doc-chart img").evaluate("x=>x.naturalWidth") > 0
            p.locator(".doc-page > p").first.click()
            p.keyboard.press("End")
            p.keyboard.type(" mundo")
            expect(p.locator(".ax-status")).to_have_text("Guardado")
            p.wait_for_function("id=>fetch('/api/art/'+id).then(r=>r.json()).then(a=>a.content.blocks[0].text==='Hola mundo')", arg=d)
            bs = p.evaluate(LEE, d)["blocks"]
            assert [x["type"] for x in bs] == ["paragraph", "callout", "chart"] and bs[1]["tone"] == "warning" and bs[2]["chart"] == g

            # 4. Hoja: gráfico de la tabla y barras de datos
            h = abre("sheet", "Ventas", {"version": 2, "active": 0, "sheets": [{"name": "V", "columns": 2, "header_rows": 1, "rows": [["Mes", "Euros"], ["Enero", 1200.5], ["Febrero", 1800]], "cols": [{"type": "auto"}, {"type": "auto", "format": "eur"}]}]})
            expect(p.locator("[data-cell=B2]")).to_have_text("1.200,50\u00a0€")
            p.locator("[data-cell=B2]").click()
            p.locator(".ax-dock button[title=Gráfico]").click()
            p.get_by_role("menuitem", name="Barras").click()
            expect(p.locator(".art-sheet-chart img")).to_be_visible()
            p.locator(".ax-dock button[title=Destacar]").click()
            p.get_by_role("menuitem", name="Barras").click()
            expect(p.locator("[data-cell=B3]")).to_have_attribute("style", __import__("re").compile("linear-gradient"))
            s = p.evaluate(LEE, h)["sheets"][0]
            assert s["charts"][0]["range"] == "A1:B3" and s["cf"][0]["op"] == "bar"

            # 5. Diseño: plantilla con marca
            abre("design", "Post", {"artboards": []})
            p.locator(".ax-start .ax-btn, .ax-canvas .ax-btn").last.click()
            p.locator(".ax-dock .ax-pop button").first.click()
            p.locator("[data-preset=ig_post]").click()
            expect(p.locator(".dz-svg")).to_have_attribute("viewBox", "0 0 1080 1350")

            # 6. Marca: una captura propone el estilo; se guarda al pulsar «Guardar»
            foto = tmp_path / "captura.png"
            im = Image.new("RGB", (800, 500), (20, 40, 60))
            ImageDraw.Draw(im).rectangle((80, 80, 400, 200), fill=(240, 160, 30))
            im.save(foto)
            aid = abre("docs", "Con marca", {"title": "Con marca", "blocks": [{"type": "paragraph", "text": "Hola"}]})
            p.locator(".ax-top [data-tool=style]").click()
            p.locator(".st-side input[type=file]").first.set_input_files(str(foto))
            nombre = p.locator(".st-side .st-in").first
            nombre.fill("Mi marca")
            p.locator(".st-side button[type=submit]").click()
            expect(p.locator(".st-row", has_text="Mi marca")).to_have_attribute("aria-pressed", "true")
            assert p.evaluate("id=>fetch('/api/art/'+id).then(r=>r.json()).then(a=>!!a.content.theme)", aid)

            # 7. Página: el tema se aplica y se puede revisar
            aid = abre("page", "Web", {"html": "<style>:root{--background:#ffffff;--text:#111111}body{background:var(--background);color:var(--text)}</style><main><h1>Hola</h1><p>Texto</p></main>", "libs": ["andromeda-page"], "downloads": []})
            p.locator(".ax-top [data-tool=style]").click()
            p.locator("[data-theme-id=tech_slate]").click()
            expect(p.locator("[data-theme-id=tech_slate]")).to_have_attribute("aria-pressed", "true")
            p.locator(".ax-top [data-tool=quality]").click()
            expect(p.get_by_test_id("quality-score")).to_be_visible()

            # 8. Complementos: solo los que se pueden instalar aquí, y ninguno se descarga solo
            p.locator(".ax-title").click()
            p.get_by_role("menuitem", name="Complementos").click()
            expect(p.get_by_test_id("packs-panel").locator("[data-pack=typst] button")).to_have_text("Instalar")
            assert p.locator("[data-pack=omniparser-v2], [data-pack=sam3]").count() == 0

            # 9. Datos: el perfil del archivo y el panel que propone
            (Path(ws) / "ventas.csv").write_text("mes,euros\n" + "".join(f"2026-{m:02d}-01,{m * 100}\n" for m in range(1, 13)), encoding="utf-8")
            aid = abre("data", "Panel", {"source": "ventas.csv", "widgets": []})
            expect(p.locator(".data-prof-n")).to_contain_text("12")
            p.get_by_test_id("data-suggested").click()
            p.wait_for_function("id=>fetch('/api/art/'+id).then(r=>r.json()).then(a=>a.content.widgets.length>0)", arg=aid)
            assert not errores, errores
            b.close()
