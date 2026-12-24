"""Fase 13 · H8: coste por servidor en /api/mcp/budget y textos en los 6 idiomas."""
from _i18n import i18n_text  # VIS-11: textos en frontend/src/i18n/<idioma>.js
import re
import types
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]


def _tool(server, name, desc="Hace algo."):
    return types.SimpleNamespace(name=name, description=desc, server_id=server, annotations={}, input_schema={"type": "object", "properties": {}})


def test_budget_per_server():
    from app import create_app
    app = create_app()
    app.state.mcp_manager = types.SimpleNamespace(_all_tools=[_tool("git", "git_status"), _tool("git", "git_log"), _tool("aws", "list_buckets", "x" * 40000)])
    r = TestClient(app).get("/api/mcp/budget")
    assert r.status_code == 200
    d = r.json()
    by = {x["server"]: x for x in d["per_server"]}
    assert by["git"]["count"] == 2 and by["aws"]["count"] == 1
    assert by["aws"]["over_budget"] is True and by["git"]["over_budget"] is False
    assert d["per_server"][0]["server"] == "aws"                       # ordenado por coste
    assert d["tool_mode"] in ("select", "on_demand", "auto") and d["estimate"] is True


def test_texts_in_six_languages():
    src = i18n_text()
    for k in ("tc_title", "tc_mode", "tc_over", "tc_tok", "tc_note", "tc_loaded"):
        assert len(re.findall(rf"'mcp\.{k}':", src)) == 6, k
