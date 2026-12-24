"""P41: OTLP apagado por defecto, formato OTel GenAI, incógnito y Sin red; métricas nuevas en /metrics."""
import yaml

from app.observability import agent_metrics as am, otlp


def test_sin_endpoint_no_envia(monkeypatch):
    monkeypatch.delenv("ANDROMEDA_OTLP_ENDPOINT", raising=False)
    enviados = []
    assert otlp.export([otlp.build_span("chat", model="m")], post=lambda u, json: enviados.append(u)) is False and not enviados


def test_formato_y_contenido_opt_in(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_OTLP_ENDPOINT", "http://127.0.0.1:6006")
    monkeypatch.delenv("ANDROMEDA_OTLP_CONTENT", raising=False)
    enviados = []
    sp = otlp.build_span("execute_tool", tool="read_file", input_tokens=10, output_tokens=3, content={"prompt": "secreto"})
    assert otlp.export([sp], post=lambda u, json: enviados.append((u, json)) or type("R", (), {"status_code": 200})(), offline=False)
    url, body = enviados[0]
    span = body["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
    claves = {a["key"] for a in span["attributes"]}
    assert url.endswith("/v1/traces") and "gen_ai.tool.name" in claves and "gen_ai.usage.input_tokens" in claves
    assert "gen_ai.prompt" not in claves and len(span["traceId"]) == 32
    monkeypatch.setenv("ANDROMEDA_OTLP_CONTENT", "1")
    assert "gen_ai.prompt" in {a["key"] for a in otlp.build_span("chat", content={"prompt": "x"})["attributes"]}


def test_incognito_y_sin_red(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_OTLP_ENDPOINT", "https://phoenix.example.com")
    sp = [otlp.build_span("chat")]
    assert otlp.export(sp, incognito=True, post=lambda u, json: 1 / 0) is False
    assert otlp.export(sp, offline=True, post=lambda u, json: 1 / 0) is False


def test_metricas_nuevas_en_metrics():
    am.tool("web_search", True)
    am.tool("web_search", False)
    am.inc("runs_completed")
    am.inc("router_escalations")
    lineas = "\n".join(am.prometheus_lines())
    for m in ("andromeda_tool_error_rate{tool=\"web_search\"}", "andromeda_goal_completion_rate", "andromeda_router_escalations_total",
              "andromeda_routing_override_total", "andromeda_memory_false_recall_total"):
        assert m in lineas
    from fastapi.testclient import TestClient

    from app import create_app
    app = create_app()
    r = TestClient(app).get("/metrics", headers={"Authorization": f"Bearer {app.state.session_token}"})
    assert r.status_code == 200 and "andromeda_router_escalations_total" in r.text


def test_promptfoo_config_valida():
    from pathlib import Path
    d = yaml.safe_load((Path(__file__).resolve().parents[1] / "eval/promptfoo/promptfooconfig.yaml").read_text())
    assert d["providers"][0]["label"] == "andromeda-local" and d["commandLineOptions"]["passRateThreshold"] >= 0.8
    assert any("ASI01" in str(t.get("description", "")) for t in d["tests"] if isinstance(t, dict))
