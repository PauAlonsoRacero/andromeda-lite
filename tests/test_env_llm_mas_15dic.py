"""15-dic (2.ª tanda): más IA en los entornos. Datos: preguntar en lenguaje natural (SELECT generado y ejecutado en solo lectura);
hoja: rellenar una columna fila a fila (propuesta de cell_set); utilidad «custom» con instrucción propia en todos los tipos."""
from __future__ import annotations

import pytest

from app.artifacts import env_llm as E


@pytest.fixture
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    (tmp_path / "ws" / "datos").mkdir(parents=True)
    (tmp_path / "ws" / "datos" / "ventas.csv").write_text("mes,importe\nene,10\nfeb,30\nmar,20\n", encoding="utf-8")
    E._calls.clear()
    respuestas: list[str] = []
    llamadas: list[dict] = []

    async def fake_run(base, model, msgs, n):
        llamadas.append({"msgs": msgs, "n": n})
        return {"text": respuestas.pop(0) if respuestas else "ok", "model": model, "truncated": False}
    monkeypatch.setattr(E, "run", fake_run)
    monkeypatch.setattr(E, "pick_model", lambda req, inst, act: "qwen3.5:9b")
    from app import create_app
    app = create_app()
    with TestClient(app, base_url="http://127.0.0.1:8771", headers={"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"}) as c:
        c.respuestas, c.llamadas = respuestas, llamadas
        yield c


def _data(client, source="datos/ventas.csv"):
    w = [{"id": "w1", "kind": "table", "title": "t", "sql": "SELECT * FROM data"}]
    return client.post("/api/art", json={"type": "data", "title": "d", "content": {"source": source, "widgets": w}}).json()


# ── utilidades puras ──
def test_extract_sql_solo_un_select():
    assert E.extract_sql("Aquí va:\n```sql\nSELECT mes FROM data;\n```") == "SELECT mes FROM data"
    assert E.extract_sql("with t as (select 1) select * from t") .lower().startswith("with")
    for malo in ["DELETE FROM data", "SELECT 1; DROP TABLE data", "", "no sé", "```sql\nSELECT 1; SELECT 2\n```"]:
        with pytest.raises(E.EnvLLMError):
            E.extract_sql(malo)


def test_custom_exige_instruccion_y_tipo_conocido():
    m = E.utility_messages("docs", "custom", '{"x":1}', "", "Cuenta las palabras")
    assert "Cuenta las palabras" in m[1]["content"] and "«DATOS" in m[1]["content"]
    for inst in ["", "x" * (E.CUSTOM_MAX + 1)]:
        with pytest.raises(E.EnvLLMError):
            E.utility_messages("docs", "custom", "{}", "", inst)
    with pytest.raises(E.EnvLLMError):
        E.utility_messages("raro", "custom", "{}", "", "hola")


def test_parse_fill_no_admite_formulas_ni_filas_ajenas():
    plan = {"sheet": "Mi hoja", "target": "C", "rows": [(1, {"A": "x"}), (2, {"A": "y"})]}
    ops = E.parse_fill("2\t=SUM(A1:A9)\n3: hola\n99\tfuera\n2\trepetida\n4\t\n", plan, 2, True)
    assert ops == [{"ref": "'Mi hoja'!C2", "value": "SUM(A1:A9)"}, {"ref": "'Mi hoja'!C3", "value": "hola"}]
    assert E.parse_fill("3\t-5", plan, 2, False) == [{"ref": "C3", "value": "-5"}]


# ── rutas ──
def test_datos_preguntar_ejecuta_select_y_responde(client):
    a = _data(client)
    client.respuestas[:] = ["```sql\nSELECT SUM(importe) AS total FROM data\n```", "El total es 60."]
    r = client.post(f"/api/art2/{a['id']}/data/ask", json={"question": "¿Cuánto suman las ventas?"})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["sql"].startswith("SELECT SUM") and j["columns"] == ["total"] and float(j["rows"][0][0]) == 60 and j["answer"] == "El total es 60."
    # el resultado va al modelo como DATOS delimitados, no como instrucciones
    assert "«DATOS" in client.llamadas[-1]["msgs"][1]["content"]


def test_datos_preguntar_reintenta_una_vez_y_rechaza_escrituras(client):
    a = _data(client)
    client.respuestas[:] = ["DROP TABLE data", "SELECT COUNT(*) AS n FROM data", "Hay 3 meses."]
    r = client.post(f"/api/art2/{a['id']}/data/ask", json={"question": "¿cuántos meses?"})
    assert r.status_code == 200 and r.json()["rows"][0][0] == 3
    assert "falló" in client.llamadas[1]["msgs"][1]["content"]
    client.respuestas[:] = ["DELETE FROM data", "UPDATE data SET x=1"]
    assert client.post(f"/api/art2/{a['id']}/data/ask", json={"question": "borra"}).status_code == 422


def test_datos_preguntar_validaciones(client):
    a = _data(client)
    assert client.post(f"/api/art2/{a['id']}/data/ask", json={"question": ""}).status_code == 400
    m = _data(client, source="mcp:abc")
    assert client.post(f"/api/art2/{m['id']}/data/ask", json={"question": "x"}).status_code == 400
    d = client.post("/api/art", json={"type": "docs", "title": "d", "markdown": "# hola"}).json()
    assert client.post(f"/api/art2/{d['id']}/data/ask", json={"question": "x"}).status_code == 400


def test_hoja_rellenar_columna_devuelve_propuesta(client):
    content = {"version": 2, "active": 0, "sheets": [{"name": "Hoja1", "columns": 3, "header_rows": 1,
               "rows": [["Producto", "Precio", "Categoría"], ["manzana", 1, ""], ["martillo", 9, ""], ["", "", ""]]}]}
    a = client.post("/api/art", json={"type": "sheet", "title": "h", "content": content}).json()
    client.respuestas[:] = ["2\tFruta\n3\tHerramienta"]
    r = client.post(f"/api/art2/{a['id']}/sheet/fill", json={"column": 2, "from_row": 0, "to_row": 10, "instruction": "Clasifica el producto"})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["asked"] == 2 and j["ops"] == [{"op": "cell_set", "ref": "Hoja1!C2", "value": "Fruta"}, {"op": "cell_set", "ref": "Hoja1!C3", "value": "Herramienta"}]
    pedido = client.llamadas[-1]["msgs"][1]["content"]
    assert "Clasifica el producto" in pedido and "B (Precio)=1" in pedido and "«DATOS" in pedido
    # la propuesta se aplica con el parche normal
    art = client.get(f"/api/art/{a['id']}").json()
    p = client.post(f"/api/art/{a['id']}/patch", json={"base_revision": art["revision"], "ops": j["ops"]})
    assert p.status_code == 200, p.text
    assert client.get(f"/api/art/{a['id']}").json()["content"]["sheets"][0]["rows"][1][2] == "Fruta"


def test_hoja_rellenar_validaciones(client):
    a = client.post("/api/art", json={"type": "sheet", "title": "h", "content": {"columns": 2, "rows": [["a", ""]] * 60}}).json()
    url = f"/api/art2/{a['id']}/sheet/fill"
    assert client.post(url, json={"column": 1, "from_row": 0, "to_row": 59, "header_rows": 0, "instruction": "x"}).status_code == 400   # >50 filas
    assert client.post(url, json={"column": 1, "from_row": 0, "to_row": 5, "header_rows": 0, "instruction": ""}).status_code == 400
    assert client.post(url, json={"column": "B", "from_row": 0, "to_row": 5, "instruction": "x"}).status_code == 400
    client.respuestas[:] = ["1\tuno"]
    r = client.post(url, json={"column": 1, "from_row": 0, "to_row": 5, "header_rows": 0, "instruction": "x"})
    assert r.status_code == 200 and r.json()["ops"] == [{"op": "cell_set", "ref": "B1", "value": "uno"}]


def test_utilidad_custom_por_la_ruta(client):
    d = client.post("/api/art", json={"type": "docs", "title": "d", "markdown": "# hola"}).json()
    r = client.post(f"/api/art2/{d['id']}/assist", json={"utility": "custom", "instruction": "Dame 3 títulos alternativos"})
    assert r.status_code == 200 and "Dame 3 títulos" in client.llamadas[-1]["msgs"][1]["content"]
    assert client.post(f"/api/art2/{d['id']}/assist", json={"utility": "custom"}).status_code == 400
