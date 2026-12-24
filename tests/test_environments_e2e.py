"""1.2 · los siete entornos de punta a punta, con el servidor real y un motor local simulado (API de OpenAI, sin GPU ni descargas):
crear → editar a mano → parche del chat → utilidad con «Aplicar» → deshacer y rehacer → reiniciar la app → exportar y abrir cada archivo.
`andromeda studio env-test` ejecuta este archivo; con `--ui` añade el recorrido en Chromium."""
from __future__ import annotations

import csv
import importlib
import io
import json
import re
import sys
import time
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent / "e2e"))
from fake_compat import llama, motor as _motor  # noqa: E402

CSV = "mes,ventas\nenero,10\nfebrero,20\n"
_LIENZO = {"tokens": {}, "artboards": [{"id": "a1", "name": "Cartel", "kind": "svg", "width": 400, "height": 300, "background": "#ffffff", "layers": [
    {"id": "c1", "type": "rect", "x": 0, "y": 0, "w": 400, "h": 100, "fill": "#3355aa"},
    {"id": "c2", "type": "text", "x": 10, "y": 150, "w": 380, "h": 40, "text": "compra ya", "color": "#111111", "fontSize": 24}]}]}

# a mano · chat · utilidad (id, respuesta del modelo, extra) · qué debe verse tras cada paso · texto que debe estar en la exportación
CASOS = {
    "docs": dict(
        content={"title": "Informe", "blocks": [{"type": "heading", "level": 1, "text": "Ventas", "id": "b1aaaaa"}, {"type": "paragraph", "text": "texto", "id": "b2aaaaa"},
                                                {"type": "table", "rows": [["Mes", "Total"], ["Enero", "10"]], "id": "b3aaaaa"}]},
        mano=[{"op": "set", "path": "/blocks/1/text", "value": "Canción y ñandú"}], chat=[{"op": "insert_block", "block": {"type": "paragraph", "text": "Cierre del chat"}}],
        util=("summary", "- Punto uno\n- Punto dos", {}), marcas=("Canción y ñandú", "Cierre del chat", "Punto dos")),
    "slides": dict(
        content={"title": "Charla", "slides": [{"layout": "title", "title": "Portada"}, {"layout": "bullets", "title": "Plan", "bullets": ["a", "b"]},
                                               {"layout": "chart", "title": "Datos", "chart": {"kind": "bar", "categories": ["x", "y"], "series": [{"name": "s", "values": [3, -2]}]}}]},
        mano=[{"op": "set", "path": "/slides/1/bullets/0", "value": "Canción y ñandú"}], chat=[{"op": "add_slide", "slide": {"layout": "bullets", "title": "Cierre del chat", "bullets": ["fin"]}}],
        util=("titles", "[1] Punto dos\n[2] Plan\n[3] Datos\n[4] Cierre del chat", {}), marcas=("Canción y ñandú", "Cierre del chat", "Punto dos")),
    "sheet": dict(
        content={"columns": 2, "rows": [["a", 1], ["b", 2], ["Total", ""]]},
        mano=[{"op": "cell_set", "ref": "A1", "value": "Canción y ñandú"}], chat=[{"op": "add_row", "before": 3, "values": ["Cierre del chat", 4]}],
        util=("formula", "=SUM(B1:B3)", {"target": {"kind": "range", "range": "B4"}}), marcas=("Canción y ñandú", "Cierre del chat", "=SUM(B1:B3)")),
    "design": dict(
        content=_LIENZO, mano=[{"op": "set", "path": "/artboards/0/name", "value": "Canción y ñandú"}],
        chat=[{"op": "add_node", "node": {"type": "text", "text": "Cierre del chat", "x": 10, "y": 220, "w": 380, "h": 40, "fontSize": 20}}],
        util=("copy", "[1] Punto dos\n[2] Cierre del chat", {}), marcas=("Canción y ñandú", "Cierre del chat", "Punto dos")),
    "data": dict(
        content={"source": "datos.csv", "widgets": [{"id": "w1", "kind": "table", "title": "Filas", "sql": "SELECT * FROM data"}]},
        mano=[{"op": "set", "path": "/widgets/0/title", "value": "Canción y ñandú"}], chat=[{"op": "add_widget", "widget": {"kind": "bar", "title": "Cierre del chat", "sql": "SELECT mes, ventas FROM data"}}],
        util=("charts", "bar ; Punto dos ; SELECT mes, ventas FROM data", {}), marcas=("Canción y ñandú", "Cierre del chat", "Punto dos")),
    "page": dict(
        content={"html": "<main><h1>Hola</h1><p>texto</p></main>"},
        mano=[{"op": "set", "path": "/html", "value": "<main><h1>Canción y ñandú</h1><p>texto</p></main>"}], chat=[{"op": "replace_text", "find": "texto", "replace": "Cierre del chat"}],
        util=("improve", "```html\n<main><h1>Canción y ñandú</h1><p>Cierre del chat</p><p>Punto dos</p></main>\n```", {}), marcas=("Canción y ñandú", "Cierre del chat", "Punto dos")),
    "whiteboard": dict(
        content={"nodes": [{"id": f"n{i}", "kind": "note", "text": f"t{i}", "x": i * 200, "y": 0, "w": 160, "h": 80} for i in range(1, 4)], "edges": [{"id": "e1", "from": "n1", "to": "n2", "label": ""}], "groups": []},
        mano=[{"op": "set", "path": "/nodes/0/text", "value": "Canción y ñandú"}], chat=[{"op": "add_node", "node": {"text": "Cierre del chat"}}],
        util=("gaps", "- Punto dos", {}), marcas=("Canción y ñandú", "Cierre del chat", "Punto dos")),
}


@pytest.fixture
def entorno(tmp_path, monkeypatch):
    """(motor, abrir): `abrir()` arranca la app sobre los mismos datos; llamarlo otra vez es cerrar y volver a abrir Andromeda."""
    from contextlib import contextmanager

    from fastapi.testclient import TestClient
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("ANDROMEDA_OLLAMA_BASE_URL", "http://127.0.0.1:9")           # sin Ollama: todo pasa por el otro motor
    (tmp_path / "ws").mkdir()
    (tmp_path / "ws" / "datos.csv").write_text(CSV, encoding="utf-8")
    from app.artifacts import env_llm
    env_llm._calls.clear()

    @contextmanager
    def abrir():
        from app import create_app
        app = create_app()
        with TestClient(app, base_url="http://127.0.0.1:8771", headers={"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"}) as c:
            yield c
    with _motor() as m:
        monkeypatch.setenv("ANDROMEDA_PROVIDERS_CONFIG", str(m.config(tmp_path / "providers.yaml")))
        monkeypatch.setattr(importlib.import_module("app.providers.registry"), "_REG", None)
        yield m, abrir


def pedir_al_chat(c, m, aid: str, rev: int, ops: list) -> dict:
    """Lo mismo que hace la columna de chat del entorno: un trabajo del agente limitado a este artefacto."""
    m.cola.append(llama("artifact_patch", {"id": aid, "base_revision": rev, "ops": ops}))
    r = c.post("/api/agent/jobs", json={"model": "mlx/qwen", "lock_model": True, "mode": "act", "artifact_id": aid, "artifact_edit_only": True,
                                        "conv_id": "artifact:" + aid, "messages": [{"role": "user", "content": "Edita el artefacto abierto: añade el cierre"}]})
    assert r.status_code == 200, r.text
    jid, fin, ya = r.json().get("job_id") or r.json().get("id"), time.time() + 40, set()
    while time.time() < fin:
        j = c.get(f"/api/agent/jobs/{jid}").json()
        if j.get("status") not in ("running", "queued", "waiting", "waiting_approval", "paused"):
            return j
        for e in j.get("events", []):
            if e.get("type") == "approval" and e.get("id") not in ya:
                ya.add(e.get("id"))
                c.post(f"/api/agent/jobs/{jid}/approve", json={"id": e["id"], "allow": True, "scope": "once"})
        time.sleep(0.1)
    raise AssertionError(f"el trabajo no terminó: {j}")


def texto_de(kind: str, fmt: str, data: bytes) -> str:
    """Abre el archivo con un lector independiente y devuelve su texto. Falla si está dañado."""
    fmt = re.split(r"[-@]", fmt)[0]                                          # png@2x, svg-dark, pdf-print: el mismo formato con otra salida
    if fmt == "excalidraw":
        return " ".join(str(e.get("originalText") or e.get("name") or "") for e in json.loads(data)["elements"])
    if fmt == "d2":
        return data.decode("utf-8")
    if fmt == "parquet":
        z = zipfile.ZipFile(io.BytesIO(data))
        assert len(z.namelist()) == 3 and all(z.read(n)[:4] == z.read(n)[-4:] == b"PAR1" for n in z.namelist())
        return ""
    if fmt == "json":
        return json.dumps(json.loads(data), ensure_ascii=False)
    if fmt == "pdf":
        from pypdf import PdfReader
        r = PdfReader(io.BytesIO(data), strict=True)
        assert len(r.pages) >= 1
        return " ".join(" ".join(p.extract_text() for p in r.pages).split())
    if fmt == "docx":
        import docx
        d = docx.Document(io.BytesIO(data))
        assert len(d.tables) == 1 and d.tables[0].cell(1, 1).text == "10"
        return "\n".join(p.text for p in d.paragraphs)
    if fmt == "pptx":
        from pptx import Presentation
        p = Presentation(io.BytesIO(data))
        for s in p.slides:
            for sh in s.shapes:                                              # nada fuera del lienzo
                assert sh.left >= 0 and sh.top >= 0 and sh.left + sh.width <= p.slide_width + 1 and sh.top + sh.height <= p.slide_height + 1, sh.name
        assert any(sh.has_chart for s in p.slides for sh in s.shapes)
        return "\n".join(sh.text_frame.text for s in p.slides for sh in s.shapes if sh.has_text_frame)
    if fmt == "xlsx":
        import openpyxl
        w = openpyxl.load_workbook(io.BytesIO(data))
        t = "\n".join(str(x) for s in w for fila in s.iter_rows(values_only=True) for x in fila if x is not None)
        assert "#REF!" not in t and "#ERROR" not in t
        return t
    if fmt == "csv":
        filas = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
        assert filas and (kind == "data" or len({len(f) for f in filas}) == 1)
        return "\n".join(";".join(f) for f in filas)
    if fmt == "svg":
        from lxml import etree
        return " ".join(etree.fromstring(data).itertext())
    if fmt == "png":
        from PIL import Image
        im = Image.open(io.BytesIO(data))
        im.load()
        assert im.width > 50 and len(im.convert("RGB").getcolors(1 << 24)) > 1        # no es una lámina en blanco
        return ""
    if fmt == "zip":
        z = zipfile.ZipFile(io.BytesIO(data))
        assert z.testzip() is None and z.namelist()
        return ""
    if fmt == "html":
        from lxml import html
        return " ".join(html.fromstring(data.decode("utf-8")).itertext())
    if fmt == "md":
        return data.decode("utf-8")
    raise AssertionError("formato sin comprobar: " + fmt)


# Lo que no se busca en el archivo: el PDF y el SVG del diseño no llevan el nombre del lienzo; la fórmula va calculada en CSV
SIN_MARCAS = {("design", "pdf"), ("design", "svg"), ("design", "html"), ("sheet", "csv"), ("page", "html")}


@pytest.mark.parametrize("kind", list(CASOS))
def test_recorrido_completo(entorno, kind):
    m, abrir = entorno
    caso = CASOS[kind]
    a_mano, del_chat, de_utilidad = caso["marcas"]
    dentro = lambda art: json.dumps(art["content"], ensure_ascii=False)                # noqa: E731
    with abrir() as c:
        a = c.post("/api/art", json={"type": kind, "title": "Prueba", "content": caso["content"]}).json()
        url = f"/api/art/{a['id']}"
        r = c.post(url + "/patch", json={"base_revision": 1, "ops": caso["mano"]})
        assert r.status_code == 200 and a_mano in dentro(r.json()), r.text
        j = pedir_al_chat(c, m, a["id"], 2, caso["chat"])
        art = c.get(url).json()
        assert art["revision"] == 3 and del_chat in dentro(art), j

        util, respuesta, extra = caso["util"]
        m.cola.append(respuesta)
        p = c.post(f"/api/art2/{a['id']}/assist", json={"utility": util, **extra}).json()
        assert p.get("ops") and p["preview"] and p["model"] == "mlx/qwen", p
        assert c.get(url).json()["revision"] == 3                                        # la vista previa no toca nada
        art = c.post(url + "/patch", json={"base_revision": p["base_revision"], "ops": p["ops"], "actor": "agent"}).json()
        assert de_utilidad in dentro(art)
        final = art["content"]

        for paso, falta in (("undo", de_utilidad), ("undo", del_chat), ("undo", a_mano)):
            art = c.post(f"{url}/{paso}", json={"base_revision": art["revision"]}).json()
            assert falta not in dentro(art), paso
        for _ in range(3):
            art = c.post(url + "/redo", json={"base_revision": art["revision"]}).json()
        assert art["content"] == final

    importlib.import_module("app.providers.registry")._REG = None
    with abrir() as c:                                                                     # cerrar y volver a abrir
        art = c.get(url).json()
        assert art["content"] == final and len(art["hist"]["back"]) == 3
        if kind == "data":
            assert "Sin datos" in c.get(url + "/export", params={"fmt": "csv"}).text        # sin actualizar lo dice; antes, 0 bytes
            res = c.post(url + "/refresh").json()
            assert len(res["widgets"]) == 3 and all(w.get("rows") for w in res["widgets"]), res
        from app.artifacts import kinds
        for fmt in kinds.get(kind).formats:
            r = c.get(url + "/export", params={"fmt": fmt})
            if fmt == "py":                                                                # código: no sale sin que la persona lo apruebe
                assert r.status_code == 403 and "requiere aprobación" in r.text
                continue
            assert r.status_code == 200 and r.content, (fmt, r.text[:200])
            t = " ".join(texto_de(kind, fmt, r.content).split())
            if (kind, fmt.split("-")[0]) not in SIN_MARCAS and re.split(r"[-@]", fmt)[0] not in ("png", "zip", "parquet"):
                for marca in caso["marcas"]:
                    assert marca in t, (fmt, marca, t[:400])
        if kind == "sheet":
            assert "7" in c.get(url + "/export", params={"fmt": "csv"}).text               # 1 + 2 + 4
        assert c.post(url + "/undo", json={}).status_code == 200                          # el historial sobrevive al reinicio


@pytest.mark.parametrize("kind", list(CASOS))
def test_un_parche_malo_no_toca_el_lienzo(entorno, kind):
    m, abrir = entorno
    with abrir() as c:
        a = c.post("/api/art", json={"type": kind, "title": "Prueba", "content": CASOS[kind]["content"]}).json()
        url = f"/api/art/{a['id']}"
        r = c.post(url + "/patch", json={"base_revision": 1, "actor": "agent", "ops": [*CASOS[kind]["mano"], {"op": "delete_block", "index": 99, "raro": 1}]})
        assert r.status_code == 400
        assert c.get(url).json()["content"] == a["content"] and c.get(url).json()["revision"] == 1


@pytest.mark.e2e
def test_interfaz_deshacer_rehacer_y_aplicar(tmp_path, monkeypatch):
    """En Chromium: utilidad → vista previa → Aplicar → Deshacer → Rehacer en los siete entornos, y el texto escrito no se pierde al deshacer."""
    from harness import stack
    from playwright.sync_api import expect, sync_playwright
    with _motor() as m:
        monkeypatch.setenv("ANDROMEDA_PROVIDERS_CONFIG", str(m.config(tmp_path / "providers.yaml")))
        monkeypatch.setenv("ANDROMEDA_OLLAMA_BASE_URL", "http://127.0.0.1:9")
        with stack(tmp_path) as (port, ws), sync_playwright() as pw:
            (Path(ws) / "datos.csv").write_text(CSV, encoding="utf-8")
            b = pw.chromium.launch()
            page = b.new_page(viewport={"width": 1440, "height": 900})
            page.set_default_timeout(12000)
            errores = []
            page.on("pageerror", lambda e: errores.append(str(e)))
            page.goto(f"http://127.0.0.1:{port}/")
            page.locator("textarea[data-composer]").wait_for()
            ids = {k: page.evaluate("""async ([type, content]) => (await (await fetch('/api/art', {method:'POST', headers:{'Content-Type':'application/json'},
                body: JSON.stringify({type, title:'Prueba', content})})).json()).id""", [k, v["content"]]) for k, v in CASOS.items()}
            assert all(ids.values()), ids
            leer = lambda aid: page.evaluate("async (id) => (await (await fetch('/api/art/' + id)).json())", aid)      # noqa: E731
            page.evaluate("window.dispatchEvent(new CustomEvent('andromeda:go-tab',{detail:'artifacts'}))")
            page.get_by_test_id("create-docs").click()                                       # la galería da paso al estudio
            expect(page.locator(".ax-shell")).to_have_attribute("data-type", "docs")
            for kind, aid in ids.items():
                page.evaluate("(id) => window.dispatchEvent(new CustomEvent('andromeda:art-open', {detail:{id}}))", aid)
                expect(page.locator(".ax-shell")).to_have_attribute("data-type", kind)
                expect(page.locator(".ax-title")).to_contain_text("Prueba")
                deshacer, rehacer = (page.locator(f".ax-steps [data-tool={x}]") for x in ("undo", "redo"))
                expect(deshacer).to_be_disabled()
                util, respuesta, extra = CASOS[kind]["util"]
                if extra:
                    continue                                                                 # necesita una celda elegida: cubierto por la API
                m.cola.append(respuesta)
                page.get_by_test_id("env-ask").click()
                page.locator(".ax-askbox .ax-pop > button").click()
                page.locator(f"[data-tool=util-{util}]").click()
                expect(page.get_by_test_id("env-util-preview")).to_be_visible()
                page.get_by_test_id("env-util-apply").click()
                expect(deshacer).to_be_enabled()
                assert leer(aid)["revision"] == 2
                deshacer.click()
                expect(rehacer).to_be_enabled()
                assert leer(aid)["hist"]["back"] == [] and "Punto dos" not in json.dumps(leer(aid)["content"], ensure_ascii=False)
                rehacer.click()
                expect(rehacer).to_be_disabled()
                assert "Punto dos" in json.dumps(leer(aid)["content"], ensure_ascii=False)
            assert not errores
            b.close()
