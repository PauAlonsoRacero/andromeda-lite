"""P9 — datos: perfil e identidad del conjunto, cuaderno marimo, Parquet con Zstandard, página interactiva sin red y puente con el SQL detrás."""
from __future__ import annotations

import ast
import base64
import csv
import hashlib
import io
import json
import re
import zipfile

import pytest

from app.agent import data_sql as Q
from app.artifacts import env_bridge, provenance
from app.artifacts.kinds import data as K
from app.artifacts.store import ArtifactStore
from app.environments import data_engine as E
from app.environments import design_system as D
from app.execution.tools import ToolError

SQL_ZONA = 'SELECT zona, SUM(importe) AS importe FROM data GROUP BY 1 ORDER BY 2 DESC'


@pytest.fixture
def raiz(tmp_path):
    r = tmp_path / "proy"
    r.mkdir()
    zonas = ["Norte", "Sur", "Este", "«Oeste» <b>"]
    with (r / "ventas.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id", "fecha", "zona", "importe", "nota", "pais"])
        for i in range(400):
            w.writerow([i, f"2026-{i % 12 + 1:02d}-{i % 28 + 1:02d}", zonas[i % 4], round(10.5 + i * 1.25, 2), "" if i % 5 else "ojo", "ES"])
        w.writerow([399, "2026-04-08", "«Oeste» <b>", 509.25, "", "ES"])            # repetida
    return r


@pytest.fixture(params=["duckdb", "sqlite"])
def motor(request, monkeypatch):
    if request.param == "sqlite":
        monkeypatch.setattr(Q, "available", lambda: False)
    else:
        pytest.importorskip("duckdb")
    return request.param


def _panel(tmp_path, raiz, **extra):
    s = ArtifactStore(tmp_path / "arts")
    a = s.create("data", "Ventas 2026", {"source": "ventas.csv", "widgets": [
        {"id": "z", "kind": "bar", "title": "Importe por zona", "sql": SQL_ZONA},
        {"id": "m", "kind": "line", "title": "Por mes", "sql": "SELECT SUBSTR(CAST(fecha AS VARCHAR), 1, 7) AS mes, SUM(importe) AS importe, COUNT(*) AS pedidos FROM data GROUP BY 1 ORDER BY 1"},
        {"id": "t", "kind": "stat", "title": "Total", "sql": "SELECT SUM(importe) AS total FROM data"},
        {"id": "d", "kind": "table", "title": "Detalle", "sql": "SELECT * FROM data LIMIT 20"}], **extra})
    s.save_data_cache(a["id"], K.refresh(a["content"], raiz))
    return s, a


# ── perfil ──
def test_perfil_de_un_csv_real_con_los_dos_motores(raiz, motor):
    p = K.profile(raiz, "ventas.csv")
    assert (p["rows"], p["total_columns"], p["engine"]) == (401, 6, motor)
    c = {x["name"]: x for x in p["columns"]}
    assert [c[k]["kind"] for k in ("id", "fecha", "zona", "importe")] == ["number", "date", "text", "number"]
    assert c["zona"]["distinct"] == 4 and c["importe"]["min"] == 10.5 and c["importe"]["max"] == 509.25
    esperado = [round(10.5 + i * 1.25, 2) for i in range(400)] + [509.25]
    assert c["importe"]["mean"] == pytest.approx(sum(esperado) / 401)
    assert c["fecha"]["min"] == "2026-01-01"
    sha = hashlib.sha256((raiz / "ventas.csv").read_bytes()).hexdigest()
    assert p["sha256"] == sha and re.fullmatch(r"ds_[0-9a-f]{16}", p["dataset_id"])
    avisos = {(w["code"], w.get("column")) for w in p["warnings"]}
    assert ("constant", "pais") in avisos and ("nulls", "nota") in avisos and any(w["code"] == "duplicates" and w["count"] == 1 for w in p["warnings"])


def test_las_consultas_propuestas_funcionan_y_no_suman_un_identificador(raiz, motor):
    w = K.profile(raiz, "ventas.csv")["suggested"]
    assert [x["kind"] for x in w][:3] == ["stat", "line", "bar"] and w[-1]["kind"] == "table"
    assert not any('SUM("id")' in x["sql"] for x in w)
    res = K.refresh(K.Data().validate({"source": "ventas.csv", "widgets": w}), raiz)
    assert not [x for x in res["widgets"] if x.get("error")] and all(x["rows"] for x in res["widgets"])


def test_perfil_aguanta_columnas_raras_y_un_archivo_sin_filas(raiz, motor):
    (raiz / "raro.csv").write_text('"a ""x""; DROP",select,"ñ 1"\n1,,3\n2,,4\n', encoding="utf-8")
    p = K.profile(raiz, "raro.csv")
    assert p["rows"] == 2 and {"code": "all_empty", "column": "select"} in p["warnings"]
    (raiz / "vacio.csv").write_text("a,b\n", encoding="utf-8")
    v = K.profile(raiz, "vacio.csv")
    assert v["rows"] == 0 and v["warnings"] == [{"code": "empty"}] and v["suggested"] == []
    with pytest.raises(ToolError):
        K.profile(raiz, "../fuera.csv")


def test_dataset_id_depende_de_los_bytes_y_de_la_consulta(raiz, motor, tmp_path):
    c = {"source": "ventas.csv", "widgets": [{"id": "a", "kind": "bar", "sql": SQL_ZONA}, {"id": "b", "kind": "bar", "sql": SQL_ZONA.replace(" FROM", "\n  FROM")}, {"id": "c", "kind": "stat", "sql": "SELECT 1"}]}
    r = K.refresh(c, raiz)
    a, b, d = r["widgets"]
    assert a["dataset_id"] == b["dataset_id"] != d["dataset_id"] and a["sha256"] == b["sha256"]
    assert r["dataset"]["dataset_id"] == K.profile(raiz, "ventas.csv")["dataset_id"]
    with (raiz / "ventas.csv").open("a", encoding="utf-8", newline="") as f:
        f.write("999,2026-01-01,Sur,1,,ES\r\n")
    r2 = K.refresh(c, raiz)
    assert r2["dataset"]["dataset_id"] != r["dataset"]["dataset_id"] and r2["widgets"][0]["sha256"] != a["sha256"]


def test_una_suma_decimal_sigue_siendo_un_numero(raiz):
    pytest.importorskip("duckdb")
    r = K.refresh({"source": "ventas.csv", "widgets": [{"id": "a", "kind": "stat", "sql": "SELECT SUM(CAST(importe AS DECIMAL(10,2))) AS t, CAST('nan' AS DOUBLE) AS n FROM data"}]}, raiz)["widgets"][0]
    assert isinstance(r["rows"][0][0], float) and r["rows"][0][1] is None
    json.dumps(r, allow_nan=False)


# ── cuaderno ──
def test_el_cuaderno_es_python_valido_repite_el_sql_y_no_deja_colar_codigo(tmp_path, raiz):
    s = ArtifactStore(tmp_path / "arts")
    malo = 'Título\nimport os; os.system("x")\n# """'
    a = s.create("data", malo, {"source": "ventas.csv", "widgets": [{"id": k, "kind": k, "title": malo, "sql": SQL_ZONA} for k in K.KINDS]})
    out, mime, name = s.export(a["id"], "py")
    arbol = ast.parse(out)
    assert mime.startswith("text/x-python") and name.endswith(".py")
    assert {x.name for n in ast.walk(arbol) if isinstance(n, ast.Import) for x in n.names} == {"marimo", "altair", "duckdb", "pandas"}
    assert not [n for n in ast.walk(arbol) if isinstance(n, ast.Attribute) and n.attr == "system"]
    assert out.decode().count(repr(SQL_ZONA)) == 5 and "marimo.App" in out.decode()
    celdas = [n for n in arbol.body if isinstance(n, ast.FunctionDef)]
    assert all(ast.unparse(c.decorator_list[0]) == "app.cell" for c in celdas)
    definidas: list = []
    for c in celdas:                                                                # marimo no admite que dos celdas definan el mismo nombre
        r = next(n for n in c.body if isinstance(n, ast.Return))
        definidas += [x.id for x in ast.walk(r) if isinstance(x, ast.Name)] if r.value else []
    assert len(definidas) == len(set(definidas))
    assert {p.arg for c in celdas for p in c.args.args} <= set(definidas)


@pytest.mark.parametrize(("archivo", "lector"), [("a.parquet", "read_parquet("), ("a.jsonl", "read_json("), ("a.tsv", "delim="), ("a.xlsx", "pd.read_excel(")])
def test_el_cuaderno_lee_cada_formato(archivo, lector):
    t = E.notebook("x", archivo, [{"id": "a", "kind": "table", "sql": "SELECT 1"}], sheet="Hoja 'A'")
    ast.parse(t)
    assert lector in t


# ── Parquet ──
def test_parquet_del_panel_con_zstd_y_tipos(tmp_path, raiz):
    duckdb = pytest.importorskip("duckdb")
    s, a = _panel(tmp_path, raiz)
    out, _mime, name = s.export(a["id"], "parquet")
    assert name.endswith(".zip")
    z = zipfile.ZipFile(io.BytesIO(out))
    assert sorted(z.namelist()) == ["d.parquet", "m.parquet", "t.parquet", "z.parquet"]
    f = tmp_path / "z.parquet"
    f.write_bytes(z.read("z.parquet"))
    (tmp_path / "d.parquet").write_bytes(z.read("d.parquet"))
    con = duckdb.connect()
    assert {r[0] for r in con.execute(f"SELECT DISTINCT compression FROM parquet_metadata('{f}')").fetchall()} == {"ZSTD"}
    assert con.execute(f"SELECT * FROM '{f}'").fetchall() == [tuple(r) for r in s.load_data_cache(a["id"])["widgets"][0]["rows"]]
    tipos = {r[0]: r[1] for r in con.execute(f"DESCRIBE SELECT * FROM '{tmp_path / 'd.parquet'}'").fetchall()}
    assert tipos["fecha"] == "DATE" and tipos["importe"] == "DOUBLE" and tipos["id"] == "BIGINT"


def test_parquet_del_archivo_entero_y_solo_select(raiz, tmp_path):
    duckdb = pytest.importorskip("duckdb")
    f = tmp_path / "todo.parquet"
    f.write_bytes(Q.to_parquet(raiz, "ventas.csv"))
    assert duckdb.connect().execute(f"SELECT COUNT(*) FROM '{f}'").fetchone() == (401,)
    f.write_bytes(Q.to_parquet(raiz, "ventas.csv", "SELECT zona FROM data -- fin"))
    otro = tmp_path / "otro.csv"
    for malo in ("DROP VIEW data", "SELECT 1; SELECT 2", f"COPY data TO '{otro}'", "SELECT 1) TO '/tmp/x' (FORMAT csv); --", f"SELECT * FROM read_csv('{tmp_path / 'todo.parquet'}')"):
        with pytest.raises(ToolError):
            Q.to_parquet(raiz, "ventas.csv", malo)
    assert not otro.exists()


def test_parquet_columnas_repetidas_y_sin_duckdb(monkeypatch, tmp_path, raiz):
    duckdb = pytest.importorskip("duckdb")
    f = tmp_path / "r.parquet"
    f.write_bytes(Q.rows_to_parquet(["a", "A", ""], [[1, "x", None], [2, "y", 3.5]], ["INTEGER", "INTEGER", "RARO"]))
    con = duckdb.connect()
    assert len(con.execute(f"SELECT * FROM '{f}'").fetchall()) == 2 and [d[0] for d in con.description] == ["a", "A_", "c3"]
    s, a = _panel(tmp_path, raiz)
    monkeypatch.setattr(Q, "available", lambda: False)
    with pytest.raises(ValueError, match="DuckDB"):
        s.export(a["id"], "parquet")


# ── página interactiva ──
def test_la_pagina_no_usa_red_y_su_guion_esta_firmado(tmp_path, raiz):
    s, a = _panel(tmp_path, raiz, theme=D.to_content(D.resolve("executive_dark")))
    out, mime, _ = s.export(a["id"], "html")
    t = out.decode()
    assert mime.startswith("text/html") and not re.search(r"(src|href)=['\"]https?:|@import|url\(", t)
    csp = re.search(r"script-src '(sha256-[^']+)'", t).group(1)
    guion = re.search(r"<script>(.*?)</script>", t, re.S).group(1)
    assert csp == "sha256-" + base64.b64encode(hashlib.sha256(guion.encode()).digest()).decode()
    assert "default-src 'none'" in t and "innerHTML" not in guion
    assert t.count("<figure data-chart=") == 2 and t.count("<svg") == 2
    assert SQL_ZONA in t and "SHA-256" in t and "ds_" in t
    assert "Oeste» <b>" not in t and "&lt;b&gt;" in t and "\\u003cb>" in t
    datos = json.loads(re.search(r"id='datos'>(.*?)</script>", t, re.S).group(1))
    assert datos["charts"][0]["series"][0]["values"] == [r[1] for r in s.load_data_cache(a["id"])["widgets"][0]["rows"]]
    assert D.resolve("executive_dark").colors["background"] in t


def test_un_hueco_no_se_dibuja_como_cero():
    w = {"kind": "bar", "columns": ["k", "v"], "rows": [["a", 1], ["b", None], ["c", 3]]}
    assert E.chart_of(w) == {"kind": "bar", "categories": ["a", "c"], "series": [{"name": "v", "values": [1, 3]}]}
    assert E.chart_of({**w, "rows": [["a", None]]}) is None and E.chart_of({**w, "kind": "table"}) is None


# ── puente ──
@pytest.mark.parametrize("destino", ["sheet", "slides", "docs"])
def test_llevar_un_grafico_a_otro_entorno_conserva_sql_conjunto_y_estilo(tmp_path, raiz, destino):
    tema = D.to_content(D.resolve("tech_slate"))
    s, a = _panel(tmp_path, raiz, theme=tema)
    r = env_bridge.send(s, a["id"], destino, section_id="z")
    fila = provenance.read(s, r["id"])["sources"][-1]
    assert fila["queries"] == [{"section": "z", "sql": SQL_ZONA}] and fila["source"] == "ventas.csv"
    assert fila["dataset"]["sha256"] == hashlib.sha256((raiz / "ventas.csv").read_bytes()).hexdigest()
    assert s.get(r["id"])["content"]["theme"]["primary"] == tema["primary"]


def test_el_tema_del_panel_se_valida(tmp_path):
    with pytest.raises(ValueError, match="theme"):
        K.Data().validate({"source": "a.csv", "widgets": [], "theme": {"system": "no-existe"}})
