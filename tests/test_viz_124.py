"""1.2 · gráficos del chat: contrato común con la interfaz, datos calculados desde el archivo, edición con JSON Patch, exportación y rutas."""
from __future__ import annotations

import asyncio
import base64
import json
import sys
import zipfile
from io import BytesIO
from pathlib import Path

import pytest

from app.viz import databridge as D
from app.viz import edit as E
from app.viz import export as X
from app.viz.schema import VizError, lint, normalize, parse

CASOS = json.loads((Path(__file__).parent / "fixtures/viz/contrato.json").read_text(encoding="utf-8"))
CSV = "region,mes,importe\nNorte,ene,10\nNorte,feb,20\nSur,ene,5\nSur,feb,50\n"
BARRAS = {"type": "bar", "title": "Ventas", "unit": "€", "labels": ["A", "B"], "series": [{"name": "Q", "values": [10, 20]}]}


def origen(x="region", **k):
    return normalize({"type": k.pop("type", "bar"), "title": f"Por {x}", "unit": "€", "source": {"file": "v.csv", "x": x, "y": "importe", **k}})


@pytest.fixture(params=["duckdb", "sqlite"])
def ws(tmp_path, request, monkeypatch):
    if request.param == "duckdb":
        pytest.importorskip("duckdb")
    else:
        monkeypatch.setitem(sys.modules, "duckdb", None)
    (tmp_path / "v.csv").write_text(CSV, encoding="utf-8")
    return tmp_path


# ── contrato: las mismas filas las lee frontend/test/viz.test.mjs ──
@pytest.mark.parametrize("c", CASOS, ids=[c["nombre"] for c in CASOS])
def test_contrato(c):
    entrada = c.get("texto") or json.dumps(c["raw"])
    if not c["ok"]:
        with pytest.raises(VizError):
            parse(entrada)
        return
    spec, _ = parse(entrada)
    assert lint(spec) == c["avisos"]
    if "titulo" in c:
        assert spec["title"] == c["titulo"]


# ── datos ──
@pytest.mark.parametrize("agg,esperado", [("sum", [30, 55]), ("avg", [15, 27.5]), ("count", [2, 2]), ("min", [10, 5]), ("max", [20, 50])])
def test_agregaciones(ws, agg, esperado):
    r = D.resolve(origen(agg=agg), ws)
    assert r["spec"]["labels"] == ["Norte", "Sur"] and r["spec"]["series"][0]["values"] == esperado
    p = r["provenance"]
    assert p["check"]["ok"] and len(p["sha256"]) == 64 and p["sql"].startswith("SELECT")


def test_filtro_y_comillas_no_rompen_la_consulta(ws):
    r = D.resolve(origen(where=[{"col": "mes", "op": "=", "value": "feb"}]), ws)
    assert r["spec"]["series"][0]["values"] == [20, 50]
    with pytest.raises(VizError, match="no devuelve datos"):
        D.resolve(origen(where=[{"col": "mes", "op": "=", "value": "x' OR '1'='1"}]), ws)


def test_columna_que_no_existe_y_columna_de_texto(ws):
    with pytest.raises(VizError, match="no existe la columna"):
        D.resolve(origen(x='region" FROM data; --'), ws)
    with pytest.raises(VizError, match="valores de texto"):          # SQLite la sumaría como 0 sin avisar
        D.resolve(normalize({"type": "bar", "source": {"file": "v.csv", "x": "region", "y": "mes"}}), ws)


def test_archivo_fuera_del_proyecto(ws):
    with pytest.raises(VizError):
        D.resolve(normalize({"type": "bar", "source": {"file": "../fuera.csv", "x": "a", "y": "b"}}), ws)


def test_si_la_comprobacion_no_cuadra_no_hay_grafico(ws, monkeypatch):
    real = D.build_sql
    monkeypatch.setattr(D, "build_sql", lambda *a: real(*a).replace('SUM("importe")', 'SUM("importe")+1'))
    with pytest.raises(VizError, match="no cuadra"):
        D.resolve(origen(), ws)


def test_cubo_para_la_seleccion_enlazada(ws):
    c = D.cube([origen()["source"], origen("mes")["source"]], ws)
    assert sorted(r[:4] for r in c["pairs"]["0>1"]) == [["Norte", "ene", 10, 1], ["Norte", "feb", 20, 1], ["Sur", "ene", 5, 1], ["Sur", "feb", 50, 1]]
    with pytest.raises(VizError, match="comparten"):
        D.cube([origen()["source"], origen("mes", where=[{"col": "region", "value": "Sur"}])["source"]], ws)


def test_linea_larga_se_reduce_sin_perder_extremos(ws):
    (ws / "v.csv").write_text("region,mes,importe\n" + "".join(f"d{i:05d},x,{1000 if i == 777 else i % 7}\n" for i in range(3000)), encoding="utf-8")
    r = D.resolve(origen(type="line"), ws)
    v = r["spec"]["series"][0]["values"]
    assert len(v) == 400 and max(v) == 1000 and r["provenance"]["groups"] == 3000 and r["spec"]["labels"][0] == "d00000"


# ── edición ──
def editar(spec, frase, *respuestas):
    cola = list(respuestas)

    async def ask(_):
        return cola.pop(0)
    return asyncio.run(E.edit(spec, frase, ask))


def ops(*o):
    return json.dumps({"ops": list(o)})


META = {"op": "add", "path": "/annotations/-", "value": {"kind": "target", "value": 25, "text": "Meta"}}


def test_editar_segundo_intento_y_cifra_inventada():
    spec = normalize(BARRAS)
    r = editar(spec, "marca el objetivo de 25", "no sé", ops(META))
    assert r["tries"] == 2 and r["spec"]["annotations"][0]["value"] == 25 and spec["annotations"] == []
    with pytest.raises(VizError, match="cifra que no está"):
        editar(spec, "marca el objetivo", ops(META), ops(META))
    with pytest.raises(VizError, match="cifra que no está"):
        editar(spec, "sube B", *[ops({"op": "replace", "path": "/series/0/values/1", "value": 99})] * 2)


def test_editar_datos_con_origen_solo_cambia_el_origen(tmp_path):
    (tmp_path / "v.csv").write_text(CSV, encoding="utf-8")
    spec = D.resolve(origen(), tmp_path)["spec"]
    with pytest.raises(VizError, match="salen de un archivo"):
        editar(spec, "pon 30 en Sur", *[ops({"op": "replace", "path": "/series/0/values/1", "value": 30})] * 2)
    r = editar(spec, "por mes", ops({"op": "replace", "path": "/source/x", "value": "mes"}))
    assert r["spec"]["series"] == [] and r["spec"]["source"]["x"] == "mes"          # hay que volver a consultar


@pytest.mark.parametrize("parche,ok", [
    ([{"op": "test", "path": "/title", "value": "Ventas"}, {"op": "replace", "path": "/title", "value": "X"}], True),
    ([{"op": "test", "path": "/title", "value": "otra"}, {"op": "replace", "path": "/title", "value": "X"}], False),
    ([{"op": "copy", "from": "/unit", "path": "/title"}], True), ([{"op": "move", "from": "/series", "path": "/series/0"}], False),
    ([{"op": "remove", "path": "/nada"}], False), ([{"op": "zap", "path": "/title"}], False), ([], False)])
def test_json_patch_es_atomico(parche, ok):
    doc = normalize(BARRAS)
    antes = json.dumps(doc)
    if ok:
        assert E.apply_patch(doc, parche) != doc
    else:
        with pytest.raises(VizError):
            E.apply_patch(doc, parche)
    assert json.dumps(doc) == antes


# ── exportación ──
def test_office_lleva_grafico_nativo():
    with zipfile.ZipFile(BytesIO(X.export(normalize(BARRAS), "pptx"))) as z:
        assert any("charts/chart" in n for n in z.namelist())
    with zipfile.ZipFile(BytesIO(X.export(normalize(BARRAS), "xlsx"))) as z:
        assert any("charts/chart" in n for n in z.namelist())
    with zipfile.ZipFile(BytesIO(X.export(normalize(BARRAS), "docx"))) as z:
        assert "Ventas" in z.read("word/document.xml").decode()


def test_csv_neutraliza_formulas_y_el_cuaderno_es_python_valido(tmp_path):
    s = normalize({**BARRAS, "labels": ["=HYPERLINK(1)", "B"]})
    assert "'=HYPERLINK" in X.export(s, "csv").decode("utf-8-sig")
    (tmp_path / "v.csv").write_text(CSV, encoding="utf-8")
    r = D.resolve(normalize({"type": "bar", "title": '"""\nimport os', "source": {"file": "v.csv", "x": "region", "y": "importe"}}), tmp_path)
    for spec, prov in ((s, None), (r["spec"], r["provenance"])):
        code = X.export(spec, "py", prov).decode()
        compile(code, "c.py", "exec")
        assert "\nimport os" not in code.replace("import marimo", "")


# ── rutas ──
@pytest.fixture
def api(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.core import workspace
    from app.routes import save_file, viz
    (tmp_path / "v.csv").write_text(CSV, encoding="utf-8")
    (tmp_path / "dl").mkdir()
    monkeypatch.setattr(workspace, "get_workspace_root", lambda: tmp_path)
    monkeypatch.setattr(save_file, "_downloads_dir", lambda: tmp_path / "dl")
    app = FastAPI()
    app.include_router(viz.router)
    return TestClient(app), tmp_path


def test_rutas_datos_y_exportacion_no_aceptan_cifras_del_cliente(api):
    c, ws = api
    spec = c.post("/api/viz/resolve", json={"spec": origen()}).json()["spec"]
    spec["series"][0]["values"] = [999, 999]                                          # el cliente las cambia: se recalculan
    r = c.post("/api/viz/export", json={"spec": spec, "format": "csv"})
    assert r.status_code == 200 and "999" not in r.text and "55" in r.text
    r = c.post("/api/viz/export", json={"spec": {**spec, "title": "Órbita año"}, "format": "csv", "save": True})
    assert r.json()["name"] == "Orbita-ano.csv" and (ws / "dl/Orbita-ano.csv").is_file()
    assert c.post("/api/viz/cube", json={"specs": [origen(), origen("mes")]}).json()["pairs"]


def test_rutas_errores_claros(api):
    c, ws = api
    assert c.post("/api/viz/resolve", json={"spec": {"type": "radar"}}).status_code == 400
    assert c.post("/api/viz/resolve", json=[1]).status_code == 400
    assert c.post("/api/viz/resolve", json={"spec": origen("nada")}).status_code == 409
    assert c.post("/api/viz/export", json={"spec": BARRAS, "format": "exe"}).status_code == 400
    assert c.post("/api/viz/image", json={"title": "x", "png": base64.b64encode(b"<svg>").decode()}).status_code == 400
    assert not list((ws / "dl").iterdir())
    png = base64.b64encode(b"\x89PNG\r\n\x1a\nxx").decode()
    assert c.post("/api/viz/image", json={"title": "../../x", "png": png}).json()["saved"] and len(list((ws / "dl").iterdir())) == 1


def test_ruta_anonimizada_no_vuelve_a_leer_el_archivo(api, monkeypatch):
    c, _ = api
    monkeypatch.setattr(D, "resolve", lambda *a: pytest.fail("ha leído el archivo"))
    r = c.post("/api/viz/export", json={"spec": {**BARRAS, "source": origen()["source"]}, "format": "csv", "masked": True})
    assert r.status_code == 200 and "v.csv" not in r.text


def test_guardar_como_artefacto_lleva_procedencia(api, monkeypatch, tmp_path):
    from app.artifacts import tools
    from app.artifacts.store import ArtifactStore
    s = ArtifactStore(tmp_path / "art")
    monkeypatch.setattr(tools, "store", lambda: s)
    c, _ = api
    a = c.post("/api/viz/pin", json={"spec": origen()}).json()
    assert a["type"] == "data" and "sha256" in json.dumps(s.get(a["id"])["content"])
    assert c.post("/api/viz/pin", json={"spec": BARRAS}).json()["type"] == "sheet"


# ── terminal ──
def test_cli_viz(tmp_path, capsys):
    from app.viz.cli import main
    (tmp_path / "v.csv").write_text(CSV, encoding="utf-8")
    md = tmp_path / "r.md"
    md.write_text("hola\n```chart\n" + json.dumps(BARRAS) + "\n```\n```chart\n{\"type\":\"radar\"}\n```\n", encoding="utf-8")
    assert main(["validate", str(md)]) == 1
    out = capsys.readouterr().out
    assert "gráfico 1: válido" in out and "gráfico 2: no válido" in out
    dst = tmp_path / "o.xlsx"
    assert main(["data", str(tmp_path / "v.csv"), "--x", "region", "--y", "importe", "--out", str(dst)]) == 0 and dst.read_bytes()[:2] == b"PK"
    assert main(["data", str(tmp_path / "v.csv"), "--x", "nada", "--y", "importe"]) == 1


def test_ruta_editar_con_una_frase(api, monkeypatch):
    from app.artifacts import env_llm
    from app.routes import art_extra
    c, _ = api
    pedido = {}

    async def run(base, model, msgs, tope, *, fmt=None):
        pedido.update(model=model, fmt=fmt)
        return {"text": ops(META)}
    monkeypatch.setattr(env_llm, "run", run)
    monkeypatch.setattr(art_extra, "_env_model", lambda req, m: ("http://x", m or "auto"))
    r = c.post("/api/viz/edit", json={"spec": BARRAS, "instruction": "objetivo de 25", "model": "m"}).json()
    assert r["spec"]["annotations"][0]["value"] == 25 and pedido["model"] == "m" and pedido["fmt"]["required"] == ["ops"]
    assert c.post("/api/viz/edit", json={"spec": BARRAS, "instruction": "sube todo"}).status_code == 422
