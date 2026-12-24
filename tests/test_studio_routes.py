"""/api/studio y `andromeda env`: la interfaz y la terminal usan los mismos motores que el agente."""
from __future__ import annotations

import base64
import io
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_environments_e2e import entorno  # noqa: E402, F401

SECS = [{"id": "s1", "layout_id": "hero", "title": "Plan 2027", "subtitle": "Qué haremos"},
        {"id": "s2", "layout_id": "comparison_table", "title": "Datos", "table": {"header": ["Mes", "Ventas"], "rows": [["ene", 10], ["feb", 20], ["mar", 15]]}}]


def _bp(env="slides", secs=None) -> dict:
    return {"env_type": env, "title": "Plan 2027", "lang": "es", "sections": secs or SECS}


@pytest.fixture
def c(entorno):  # noqa: F811
    _m, abrir = entorno
    with abrir() as cli:
        yield cli


def _ok(r):
    assert r.status_code == 200, r.text
    return r.json()


def _montar(c, env="slides", secs=None, **k) -> dict:
    return _ok(c.post("/api/studio/assemble", json={"blueprint": _bp(env, secs), "theme": "swiss_minimal", **k}))


def _captura(color=(20, 40, 60)) -> str:
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (800, 500), color)
    ImageDraw.Draw(im).rectangle((80, 80, 400, 200), fill=(240, 160, 30))
    b = io.BytesIO()
    im.save(b, "PNG")
    return "data:image/png;base64," + base64.b64encode(b.getvalue()).decode()


def test_catalogo_y_marcas(c):
    cat = _ok(c.get("/api/studio/catalog"))
    assert len(cat["themes"]) == 9 and cat["brands"] == [] and "hero" in cat["layouts"] and len(cat["canvas"]) == 5 and cat["canvas"][0]["size"]
    propuesta = _ok(c.post("/api/studio/style/clone", json={"image": _captura(), "name": "Mi captura"}))
    assert _ok(c.get("/api/studio/brands"))["brands"] == [], "clonar no guarda nada"
    m = _ok(c.post("/api/studio/brands", json={"brand": propuesta["brand"]}))
    assert m["revision"] == 1
    n = _ok(c.put(f"/api/studio/brands/{m['id']}", json={"brand": {**propuesta["brand"], "name": "Otra"}, "revision": 1}))
    assert n["name"] == "Otra" and c.put(f"/api/studio/brands/{m['id']}", json={"brand": propuesta["brand"], "revision": 1}).status_code == 409
    a = _montar(c, brand=m["id"])
    from app.artifacts import aci
    assert aci.style_of(a).colors["primary"].lower() == n["colors"]["primary"].lower()
    assert _ok(c.delete(f"/api/studio/brands/{m['id']}"))["ok"] and c.post("/api/studio/brands", json={"brand": {"name": ""}}).status_code == 400
    assert c.post("/api/studio/style/clone", json={"image": "data:image/png;base64,AAAA"}).status_code == 400


def test_el_esquema_se_revisa_se_cambia_y_se_monta(c):
    r = _ok(c.post("/api/studio/blueprint/check", json={"blueprint": _bp(), "theme": "tech_slate"}))
    assert set(r["previews"]) == {"s1", "s2"} and r["previews"]["s1"].startswith("<svg") and "grid_3_cards" not in r["options"]["s1"]
    destino = next(x for x in r["options"]["s2"] if x != "comparison_table")
    r2 = _ok(c.post("/api/studio/blueprint/relayout", json={"blueprint": r["blueprint"], "section": "s2", "layout_id": destino}))
    assert r2["blueprint"]["sections"][1]["layout_id"] == destino
    assert c.post("/api/studio/blueprint/relayout", json={"blueprint": r["blueprint"], "section": "s1", "layout_id": "grid_3_cards"}).status_code == 400
    a = _montar(c)
    b = _ok(c.post("/api/studio/assemble", json={"blueprint": {**_bp(), "title": "Otro plan"}, "id": a["id"], "theme": "tech_slate"}))
    assert b["id"] == a["id"] and b["revision"] == a["revision"] + 1
    assert c.post("/api/studio/assemble", json={"blueprint": _bp("docs"), "id": a["id"]}).status_code == 400
    assert c.post("/api/studio/assemble", json={"blueprint": _bp(), "incognito": True}).status_code == 403
    assert c.post("/api/studio/assemble", json={"blueprint": {"env_type": "slides"}}).status_code == 400


def test_el_modelo_propone_el_esquema(entorno):  # noqa: F811
    m, abrir = entorno
    with abrir() as c:
        m.cola.append(json.dumps(_bp()))
        r = _ok(c.post("/api/studio/blueprint", json={"env_type": "slides", "ask": "Presenta el plan de 2027", "model": "mlx/qwen", "theme": "executive_dark"}))
        assert [s["id"] for s in r["blueprint"]["sections"]] == ["s1", "s2"] and r["model"] == "mlx/qwen"
        assert _ok(c.get("/api/art"))["artifacts"] == [], "el esquema no crea nada hasta que la persona lo monta"
        assert c.post("/api/studio/blueprint", json={"env_type": "slides", "ask": ""}).status_code == 400
        d = _ok(c.post("/api/studio/blueprint", json={"env_type": "docs", "ask": "Informe de ventas", "draft": True}))
        assert d["model"] == "" and d["blueprint"]["sections"]


def test_medir_ver_y_comparar(c):
    a = _montar(c)
    r = _ok(c.get(f"/api/studio/{a['id']}/check"))
    assert r["ok"] and r["score"] >= 8.5
    im = c.get(f"/api/studio/{a['id']}/view", params={"section": "s1", "side": 640})
    assert im.headers["content-type"] == "image/png" and im.content[:4] == b"\x89PNG"
    assert _ok(c.get(f"/api/studio/{a['id']}/view", params={"marks": True}))["marks"]
    _ok(c.post(f"/api/art/{a['id']}/patch", json={"base_revision": 1, "ops": [{"op": "set", "path": "/slides/0/title", "value": "Un título muy distinto"}]}))
    d = _ok(c.get(f"/api/studio/{a['id']}/diff", params={"base": 1, "section": "s1"}))
    assert d["ssim"] < 1 and d["boxes"] and d["image"].startswith("data:image/png")
    assert c.get("/api/studio/noexiste/check").status_code in (400, 404)


@pytest.mark.parametrize("env", ["slides", "docs", "sheet", "design", "whiteboard", "page"])
def test_cambiar_de_tema_no_toca_el_contenido_y_se_deshace(c, env):
    a = _montar(c, env)
    from app.artifacts import aci
    b = _ok(c.post(f"/api/studio/{a['id']}/restyle", json={"theme": "executive_dark"}))
    from app.environments import design_system as D
    oscuro = D.resolve("executive_dark").colors["background"]
    assert b["revision"] == 2 and aci.style_of(b).colors["background"] == oscuro
    assert [s["title"] for s in aci.sections(b)] == [s["title"] for s in aci.sections(a)]
    assert "Plan 2027" in json.dumps(b["content"], ensure_ascii=False)
    assert _ok(c.get(f"/api/studio/{a['id']}/check"))["ok"]
    v = _ok(c.post(f"/api/art/{a['id']}/undo", json={}))
    assert _ok(c.get(f"/api/art/{a['id']}"))["content"] == a["content"], v


def test_enviar_lienzo_redline_y_parquet(c):
    doc = _montar(c, "docs")
    s = _ok(c.post(f"/api/studio/{doc['id']}/send", json={"to": "slides"}))
    assert s["type"] == "slides" and s["id"] != doc["id"]
    _ok(c.post(f"/api/art/{doc['id']}/patch", json={"base_revision": 1, "ops": [{"op": "set", "path": "/title", "value": "Plan nuevo"}]}))
    r = c.get(f"/api/studio/{doc['id']}/redline", params={"base": 1})
    assert r.status_code == 200 and r.content[:2] == b"PK" and "cambios.docx" in r.headers["content-disposition"]
    d = _montar(c, "design")
    n = len(d["content"]["artboards"])
    d2 = _ok(c.post(f"/api/studio/{d['id']}/canvas", json={"preset": _ok(c.get("/api/studio/catalog"))["canvas"][0]["id"], "content": {"title": "Oferta"}}))
    assert len(d2["content"]["artboards"]) == n + 1 and "Oferta" in json.dumps(d2["content"]["artboards"][-1])
    assert c.get(f"/api/studio/{doc['id']}/data/parquet").status_code == 400
    p = _ok(c.post("/api/studio/data/profile", json={"source": "datos.csv"}))
    assert p["columns"] and c.post("/api/studio/data/profile", json={"source": "../fuera.csv"}).status_code == 400


def test_complementos_solo_los_que_se_pueden_bajar(c):
    ps = {p["id"]: p for p in _ok(c.get("/api/studio/packs"))["packs"]}
    assert ps["omniparser-v2"]["state"] == "blocked" and ps["sam3"]["state"] == "manual" and all(p["fallback"] for p in ps.values())
    assert c.post("/api/studio/packs/omniparser-v2").status_code == 400 and c.post("/api/studio/packs/nada").status_code == 400
    assert _ok(c.delete("/api/studio/packs/rf-detr")) == {"removed": False} and c.delete("/api/studio/packs/nada").status_code == 400


def test_mejorar_avisa_si_el_modelo_no_responde(entorno):  # noqa: F811
    m, abrir = entorno
    with abrir() as c:
        a = _montar(c)
        r = c.post(f"/api/studio/{a['id']}/improve", json={"model": "mlx/qwen"})
        evs = [json.loads(x[6:]) for x in r.text.splitlines() if x.startswith("data: ")]
        assert evs[0]["type"] == "check" and evs[-1]["type"] == "done", evs


def test_la_terminal_hace_lo_mismo(tmp_path, monkeypatch, capsys):
    from app.control_plane.studio_cli import doctor_vision, main
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    f = tmp_path / "bp.json"
    f.write_text(json.dumps(_bp()), encoding="utf-8")
    assert main(["validate", str(f)]) == 0 and "2 secciones" in capsys.readouterr().out
    assert main(["create", str(f), "--theme", "tech_slate", "--json"]) == 0
    aid = json.loads(capsys.readouterr().out)["id"]
    assert main(["check", aid]) == 0 and "/10" in capsys.readouterr().out
    assert main(["restyle", aid, "--theme", "editorial_paper"]) == 0 and main(["send", aid, "docs"]) == 0 and main(["list"]) == 0
    assert "docs" in capsys.readouterr().out
    out = tmp_path / "plan.pptx"
    assert main(["export", aid, "--out", str(out)]) == 0 and out.read_bytes()[:2] == b"PK"
    assert main(["export", aid, "--out", str(out)]) == 1 and "ya existe" in capsys.readouterr().err
    assert main(["inspect", "nada"]) == 1
    assert doctor_vision([]) == 0 and "AGPL" in capsys.readouterr().out


def test_la_diapositiva_se_ve_como_en_el_archivo_y_dice_donde_se_edita(c):
    a = _montar(c)
    svg = c.get(f"/api/studio/{a['id']}/slide", params={"n": 0, "rev": 1})
    assert svg.headers["content-type"].startswith("image/svg") and "Plan 2027" in svg.text and "max-age" in svg.headers["cache-control"]
    fs = {f["field"]: f for f in _ok(c.get(f"/api/studio/{a['id']}/slide", params={"n": 0, "fields": True}))["fields"]}
    assert set(fs) == {"title", "subtitle"} and fs["title"]["size"] > fs["subtitle"]["size"] and all(0 <= v <= 100 for v in fs["title"]["box"])
    assert "table" in {f["field"] for f in _ok(c.get(f"/api/studio/{a['id']}/slide", params={"n": 1, "fields": True}))["fields"]}
    assert c.get(f"/api/studio/{a['id']}/slide", params={"n": 9}).status_code == 400


def test_lo_que_genera_el_modelo_sale_con_tema_y_con_cifras_y_cronologia():
    from app.artifacts.gen import text as T
    from app.artifacts.gen.base import Job
    d = {"title": "Plan", "theme": "oscuro", "slides": [{"layout": "title", "title": "Plan"}, {"layout": "kpi", "title": "Cifras", "kpis": [{"value": "12 %", "label": "Alza"}, {"value": "3", "label": "Tiendas", "delta": "+1"}]},
         {"layout": "timeline", "title": "Pasos", "steps": [{"when": "Enero", "title": "Empezar"}, {"title": "Abrir"}]}, {"layout": "kpi", "title": "Sin cifras", "kpis": [], "bullets": ["Una idea"]}]}
    job = Job(kind="slides", mode="create", ask="Presenta el plan", content={"title": "x", "slides": []})
    b = T.slides_build(job, json.dumps(d), False).content
    assert b["theme"]["system"] == "executive_dark" and [s["layout"] for s in b["slides"]] == ["title", "kpi", "timeline", "bullets"]
    e = Job(kind="slides", mode="edit", ask="Ponla azul", content=b)
    r = T.slides_build(e, json.dumps({"edits": [], "colors": {"primary": "#0b5394", "background": "#ffffff", "text": "#111111"}}), False).content
    from app.environments import design_system as D
    assert D.from_content(r["theme"]).colors["background"] == "#ffffff" and r["slides"] == b["slides"]


def test_grafico_tal_como_sale_en_el_archivo(c):
    """La pantalla enseña el mismo dibujo que el archivo: por id en un documento, por posición en una hoja."""
    g = {"kind": "bar", "categories": ["Q1", "Q2"], "series": [{"name": "Ventas", "values": [1, 2]}]}
    d = _ok(c.post("/api/art", json={"type": "docs", "title": "I", "content": {"title": "I", "blocks": [{"type": "chart", "id": "b1grafico", "text": "Ventas", "chart": g}]}}))
    ref = "b1grafico"
    r = c.get(f"/api/studio/{d['id']}/chart", params={"ref": ref})
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml") and r.text.startswith("<svg") and "Q2" in r.text
    h = _ok(c.post("/api/art", json={"type": "sheet", "title": "H", "content": {"version": 2, "active": 0, "sheets": [{
        "name": "V", "columns": 2, "header_rows": 1, "rows": [["Mes", "Euros"], ["Enero", 1200], ["Febrero", "=B2*2"]], "charts": [{"kind": "bar", "range": "A1:B3"}]}]}}))
    r = c.get(f"/api/studio/{h['id']}/chart", params={"ref": "0.0"})
    assert r.status_code == 200 and "Febrero" in r.text
    for mala in ("0.7", "9.0", "nada", "../x"):
        assert c.get(f"/api/studio/{h['id']}/chart", params={"ref": mala}).status_code == 400


def test_quitar_el_fondo_de_una_imagen(c):
    """La foto del lienzo pasa a tener transparencia, en una revisión que se deshace; sin foto lo dice."""
    capas = [{"id": "foto", "type": "image", "x": 0, "y": 0, "w": 400, "h": 250, "src": _captura()}, {"id": "t1", "type": "text", "x": 10, "y": 260, "w": 300, "h": 40, "text": "Hola"}]
    d = _ok(c.post("/api/art", json={"type": "design", "title": "D", "content": {"tokens": {}, "artboards": [{"id": "a1", "name": "A", "kind": "svg", "width": 400, "height": 320, "source": "<svg xmlns=\"http://www.w3.org/2000/svg\"/>", "layers": capas}]}}))
    r = _ok(c.post(f"/api/studio/{d['id']}/cut", json={"section": "a1", "layer": "foto"}))
    from PIL import Image
    a = _ok(c.get(f"/api/art/{d['id']}"))
    foto = a["content"]["artboards"][0]["layers"][0]
    im = Image.open(io.BytesIO(base64.b64decode(foto["src"].split(",", 1)[1])))
    assert a["revision"] == 2 and r and im.mode == "RGBA" and im.getpixel((2, 2))[3] == 0 and im.getpixel((im.width * 3 // 10, im.height * 28 // 100))[3] == 255
    assert c.post(f"/api/studio/{d['id']}/cut", json={"section": "a1", "layer": "t1"}).status_code == 400


# ── 1.2: piezas atadas a una hoja, paquete de entrega y marca desde un archivo ──
def test_atar_un_grafico_soltarlo_y_llevarse_el_paquete(c):
    import zipfile
    h = c.post("/api/art", json={"type": "sheet", "title": "Ventas", "content": {"version": 2, "active": 0, "sheets": [{"name": "D", "columns": 2, "rows": [["Mes", "€"], ["Enero", 1000], ["Febrero", 1500]]}]}}).json()
    s = c.post("/api/art", json={"type": "slides", "title": "P", "content": {"title": "P", "slides": [{"layout": "chart", "title": "Sube", "chart": {"kind": "bar", "categories": ["x"], "series": [{"name": "y", "values": [1]}]}}]}}).json()
    fuente = c.get(f"/api/studio/{s['id']}/links").json()["sources"][0]
    r = c.post(f"/api/studio/{s['id']}/links", json={"target": 0, "source": fuente["source"], "ref": fuente["ref"]})
    assert r.status_code == 200 and r.json()["artifact"]["content"]["slides"][0]["chart"]["series"][0]["values"] == [1000, 1500]
    assert c.post(f"/api/art/{h['id']}/patch", json={"base_revision": 1, "ops": [{"op": "set", "path": "/sheets/0/rows/2/1", "value": 1900}]}).status_code == 200
    a = c.get(f"/api/art/{s['id']}").json()
    assert a["content"]["slides"][0]["chart"]["series"][0]["values"] == [1000, 1900]
    assert c.post(f"/api/studio/{s['id']}/links", json={}).json()["changed"] == []
    assert c.post(f"/api/studio/{s['id']}/links", json={"target": a["content"]["slides"][0]["id"]}).json()["links"] == []
    assert c.post(f"/api/studio/{s['id']}/links", json={"target": 0, "source": h["id"], "ref": "No!A1:B2"}).status_code == 400
    z = c.get(f"/api/art/{s['id']}/bundle")
    assert z.status_code == 200 and any(n.endswith(".pptx") for n in zipfile.ZipFile(io.BytesIO(z.content)).namelist())


def test_marca_desde_un_powerpoint(c):
    from test_entornos_motores_1227 import archivo_de_empresa
    f = "data:application/octet-stream;base64," + base64.b64encode(archivo_de_empresa()).decode()
    r = _ok(c.post("/api/studio/style/clone", json={"image": f, "file_name": "acme.pptx", "name": "Acme"}))
    assert r["brand"]["colors"]["primary"] == "#7a1fa2" and _ok(c.post("/api/studio/brands", json={"brand": r["brand"]}))["name"] == "Acme"


def test_encargo_de_imagen_con_la_paleta():
    from app.routes.images import GenRequest, _brief
    texto, w, h = _brief(GenRequest(prompt="un puerto al amanecer sin texto", ratio=16 / 9, theme="ocean_brief", space="left"))
    assert "#" in texto and "unmarked" in texto and w > h and not w % 64
