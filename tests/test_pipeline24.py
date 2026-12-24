import sqlite3

import pytest

from scripts.bench_pipeline import extract, validate

BASE = {
    "sold": "SELECT pid, SUM(qty) AS units FROM sales WHERE status='paid' GROUP BY pid",
    "received": "SELECT pid, SUM(qty) AS units FROM deliveries WHERE status='received' GROUP BY pid",
}
JOIN = " FROM products p LEFT JOIN sold s ON s.pid=p.id LEFT JOIN received r ON r.pid=p.id"
BALANCE = "initial+coalesce(r.units,0)-coalesce(s.units,0)"


def test_pipeline_contract():
    report = "SELECT id,price*coalesce(s.units,0) AS revenue," + BALANCE + " AS balance" + JOIN
    reorder = "SELECT id,minimum-(" + BALANCE + ") AS needed" + JOIN + " WHERE minimum>" + BALANCE
    assert validate(dict(BASE, report=report, reorder=reorder), 100) == 400


def test_wrong_logic():
    with pytest.raises(ValueError, match="sold"):
        validate(dict(BASE, sold=BASE["sold"].replace("paid", "cancelled")), 10)


def test_no_other_statements():
    with pytest.raises(sqlite3.DatabaseError):
        validate(dict(BASE, report="DELETE FROM sales"), 1)


def test_diff_contract():
    text = "--- a/sold.sql\n+++ b/sold.sql\n@@ -1 +1,2 @@\n-SELECT 0 AS pending\n+SELECT pid\n+FROM sales\n"
    assert extract(text, "sold") == "SELECT pid\nFROM sales"
    for other in (text + text, text.replace("pending", "other"), text.replace("sales", "sales; SELECT 1")):
        with pytest.raises(ValueError):
            extract(other, "sold")


def test_schema_language_is_local_and_tracks_changes(tmp_path, monkeypatch):
    from app.agent.loop import AgentLoop
    from app.agent.tools import ToolContext
    from app.agent.registry import build_registry
    from app.context import meter
    from app.core.workspace import Workspace

    m = meter.ContextMeter(tmp_path / "meter.db")
    loop = AgentLoop(build_registry(), None, ToolContext(Workspace(tmp_path)), meter=m)
    seen = []

    def detect(text):
        seen.append(len(text))
        return "es"

    monkeypatch.setattr(meter, "detect_lang", detect)
    schemas = [{"description": "una prueba " * 1000}]
    first = loop._schema_cost(schemas)
    m._ratios["es"] = (2.0, 100)
    assert loop._schema_cost(schemas) != first
    assert len(seen) == 1
    schemas[0]["description"] = "otra prueba"
    loop._schema_cost(schemas)
    assert len(seen) == 2


def test_compact_editor_preserves_tool_contract(tmp_path, monkeypatch):
    import asyncio
    from app.agent.loop import ModelReply
    from app.agent.tools import ToolContext
    from app.agent.registry import build_registry
    from app.agent.subagents import run_subagent
    from app.core.workspace import Workspace

    captured = []

    async def chat(messages, opts):
        captured.append(opts["tools"])
        return ModelReply('{"summary":"ok"}')

    for enabled in ("0", "1"):
        monkeypatch.setenv("ANDROMEDA_EDITOR_COMPACT", enabled)
        asyncio.run(
            run_subagent(
                "editor", "revisa", registry=build_registry(patch=True), ctx=ToolContext(Workspace(tmp_path)), chat=chat
            )
        )

    def contract(tools):
        return {
            s["function"]["name"]: (
                s["function"]["parameters"]["required"],
                {k: v.get("type") for k, v in s["function"]["parameters"]["properties"].items()},
            )
            for s in tools
        }

    assert contract(captured[0]) == contract(captured[1])
    assert len(str(captured[1])) <= len(str(captured[0]))


def test_missing_dependency():
    with pytest.raises(ValueError, match="faltan vistas"):
        validate(dict(BASE, report="SELECT id,0 AS revenue, initial AS balance FROM products"), 1)
