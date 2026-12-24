"""Fase 10.2-D · medidor de tokens de herramientas, presupuesto por tamaño de modelo y búsqueda BM25 local."""
import json

import pytest

from app.mcp import tool_budget as tb
from app.mcp.protocol import MCPTool


def mk(n, desc="descripción", props=3):
    return MCPTool(f"tool_{n}", desc, {"type": "object", "properties": {f"p{i}": {"type": "string"} for i in range(props)}}, "srv")


@pytest.mark.parametrize("modelo,esperado", [("qwen3:8b", 8.0), ("gemma3:27b-it-q4_K_M", 27.0), ("llama3.2:3b", 3.0),
                                              ("granite:350m", 0.35), ("qwen3:30b-a3b", 30.0), ("mistral:latest", None), ("", None)])
def test_tamano_a_partir_del_nombre(modelo, esperado):
    assert tb.parse_params_b(modelo) == esperado


def test_umbrales_por_banda_y_desconocido_es_conservador():
    assert tb.thresholds_for(8).max_tools == 10 and tb.thresholds_for(14).max_tools == 15 and tb.thresholds_for(27).max_tools == 25
    assert tb.thresholds_for(None) == tb.thresholds_for(7)


def test_la_medida_coincide_con_el_recuento_dentro_del_10_por_ciento():
    tools = [mk(i) for i in range(5)]
    m = tb.measure(tools)
    real = sum(len(t.name + t.description + json.dumps(t.input_schema, separators=(",", ":"))) for t in tools) / 4
    assert abs(m["tokens"] - real) / real < 0.10 and m["count"] == 5


def test_presupuesto_nunca_supera_el_15_por_ciento_del_contexto():
    a = tb.assess([mk(i) for i in range(3)], num_ctx=8192, params_b=27)
    assert a["budget_tokens"] == int(8192 * 0.15) and a["pct_ctx"] is not None


def test_demasiadas_herramientas_sugiere_busqueda():
    a = tb.assess([mk(i) for i in range(40)], num_ctx=16384, params_b=8)
    assert "too_many_tools" in a["reasons"] and a["suggest_search"] and a["estimate"]
    assert not tb.assess([mk(i) for i in range(3)], num_ctx=32768, params_b=8)["suggest_search"]


def test_sin_capacidad_tools_se_desactivan_los_conectores_y_desconocida_no():
    assert tb.assess([mk(1)], num_ctx=8192, has_tools_capability=False)["disable_connectors"] is True
    a = tb.assess([mk(1)], num_ctx=8192, has_tools_capability=None)
    assert a["disable_connectors"] is False and "no_tools_capability" not in a["reasons"]


def test_busqueda_bm25_encuentra_la_herramienta_correcta():
    tools = [MCPTool("create_issue", "Crea una incidencia en el repositorio", {}, "gh"),
             MCPTool("list_pull_requests", "Lista pull requests abiertas", {}, "gh"),
             MCPTool("send_email", "Envía un correo electrónico", {}, "gm"),
             MCPTool("get_weather", "Tiempo actual", {}, "w")]
    ix = tb.ToolIndex(tools)
    assert ix.search("crear una incidencia")[0]["name"] == "create_issue"
    assert ix.search("correo")[0]["name"] == "send_email"
    assert ix.search("pull requests")[0]["name"] == "list_pull_requests"
    assert ix.search("zzz") == [] and ix.search("") == [] and tb.ToolIndex([]).search("x") == []
    assert len(ix.search("a e i o", k=1)) <= 1


def test_ruta_budget_sin_gestor(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    with TestClient(create_app()) as c:
        r = c.get("/api/mcp/budget", params={"num_ctx": 8192, "params_b": 8, "query": "correo"}).json()
        assert r["budget_tools"] == 10 and isinstance(r["search"], list) and r["capability_known"] is False and r["tokens"] >= 0
