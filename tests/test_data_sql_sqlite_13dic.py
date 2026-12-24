"""13-dic: sin duckdb (la app empaquetada no lo trae) las consultas de datos usan SQLite con las mismas garantías de solo lectura."""
import builtins
import json

import pytest

from app.agent import data_sql
from app.agent.tools import ToolError


@pytest.fixture
def no_duckdb(monkeypatch):
    real = builtins.__import__

    def fake(name, *a, **k):
        if name == "duckdb":
            raise ImportError("sin duckdb")
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", fake)


@pytest.fixture
def ws(tmp_path):
    (tmp_path / "ventas.csv").write_text("mes;importe;region\nene;100;norte\nene;50,5;sur\nfeb;200;norte\n", encoding="utf-8")
    (tmp_path / "items.json").write_text(json.dumps([{"a": 1, "b": "x"}, {"a": 2, "b": "y", "c": [1, 2]}]), encoding="utf-8")
    (tmp_path / "t.jsonl").write_text('{"k": 1}\n{"k": 3}\n', encoding="utf-8")
    return tmp_path


def test_csv_with_semicolons_and_decimal_commas(ws, no_duckdb):
    r = data_sql.run_query(ws, "ventas.csv", "SELECT mes, SUM(importe) AS total FROM data GROUP BY mes ORDER BY mes")
    assert r["engine"] == "sqlite" and r["columns"] == ["mes", "total"] and r["data"] == [["ene", 150.5], ["feb", 200]]
    assert data_sql.run_query(ws, "ventas.csv", "SELECT COUNT(*) FROM ventas")["data"] == [[3]]          # también con el nombre del archivo


def test_json_and_jsonl(ws, no_duckdb):
    assert data_sql.run_query(ws, "items.json", "SELECT a, b, c FROM data ORDER BY a")["data"] == [[1, "x", None], [2, "y", "[1, 2]"]]
    assert data_sql.run_query(ws, "t.jsonl", "SELECT SUM(k) FROM data")["data"] == [[4]]


@pytest.mark.parametrize("sql", ["DELETE FROM data", "SELECT 1; DROP TABLE data", "ATTACH DATABASE '/tmp/x.db' AS x", "PRAGMA table_info(data)",
                                 "WITH x AS (SELECT 1) INSERT INTO data SELECT * FROM x", "CREATE TABLE z(a)"])
def test_read_only(ws, no_duckdb, sql):
    with pytest.raises(ToolError):
        data_sql.run_query(ws, "ventas.csv", sql)


def test_timeout_and_path_escape(ws, no_duckdb):
    with pytest.raises(ToolError, match="canceló"):
        data_sql.run_query(ws, "ventas.csv", "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM r) SELECT COUNT(*) FROM r", timeout=0.3)
    with pytest.raises(ToolError):
        data_sql.run_query(ws, "../fuera.csv", "SELECT 1")


def test_wrong_table_gives_hint(ws, no_duckdb):
    with pytest.raises(ToolError, match="FROM data"):
        data_sql.run_query(ws, "ventas.csv", "SELECT * FROM inventario")


def test_tool_is_registered_without_duckdb(no_duckdb):
    from app.agent.tools import ToolRegistry
    reg = ToolRegistry()
    data_sql.register_data_tools(reg)
    assert reg.get("query_data") is not None


@pytest.mark.parametrize("sql", ["SELECT length(zeroblob(500000000))", "SELECT length(printf('%.*c', 500000000, 'x'))", "SELECT length(randomblob(300000000))"])
def test_huge_values_are_refused_not_allocated(ws, no_duckdb, sql):
    try:
        r = data_sql.run_query(ws, "ventas.csv", sql)
    except ToolError:
        return                                                   # «string or blob too big»: rechazado
    assert r["data"][0][0] in (None, 0) or r["data"][0][0] <= 20_000_000      # nunca un valor de cientos de MB
