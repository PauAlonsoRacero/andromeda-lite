"""1.2 — Analíticas: el resumen sale de lo guardado en disco, cuenta los fallos del chat y habla de un solo periodo."""
import asyncio
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.metrics import chat_record, report
from app.metrics.agent_spans import AgentSpanStore
from app.metrics.report_texts import TEXTS
from app.metrics.summary import bucket_starts, build, previous_since
from app.observability.metrics import MetricsCollector

NOW = datetime(2026, 12, 22, 13, 25).timestamp()


def _build(range_="7d", **kw):
    base = {"traces": [], "runs": [], "usage": [], "tools": []}
    return build(range_, NOW, **{**base, **kw})


def test_buckets_are_local_days_or_hours():
    dias = [datetime.fromtimestamp(t) for t in bucket_starts("7d", NOW)]
    assert len(dias) == 7 and all((d.hour, d.minute) == (0, 0) for d in dias) and dias[-1].day == 22
    horas = [datetime.fromtimestamp(t) for t in bucket_starts("24h", NOW)]
    assert len(horas) == 24 and all(h.minute == 0 for h in horas) and horas[-1].hour == 13


def test_turns_join_chat_and_agent_and_match_the_chart():
    r = _build(traces=[{"ts": NOW - 60, "latency_ms": 1000, "ttft_ms": 200, "success": True},
                       {"ts": NOW - 90, "latency_ms": 0, "ttft_ms": 0, "success": False}],
               runs=[{"ts": NOW - 86400, "total_ms": 3000, "cancelled": 0, "failed": 0},
                     {"ts": NOW - 86400, "total_ms": 9000, "cancelled": 1, "failed": 0}])
    t = r["totals"]
    assert (t["turns"], t["chat"], t["agent"], t["errors"], t["cancelled"]) == (4, 2, 2, 1, 1)
    assert t["success_pct"] == pytest.approx(66.7)                  # el cancelado no cuenta ni a favor ni en contra
    assert t["p50_ms"] == 2000                                      # solo respuestas terminadas
    assert sum(b["turns"] for b in r["series"]) == 4 and sum(b["errors"] for b in r["series"]) == 1
    assert [b["turns"] for b in r["series"]] == [0, 0, 0, 0, 0, 2, 2]


def test_empty_period_has_no_invented_figures():
    t = _build("30d")["totals"]
    assert t["turns"] == 0 and t["success_pct"] is None and t["p50_ms"] is None and t["tok_per_s"] is None


def test_models_and_speed_are_weighted_by_time():
    rows = [{"ts": NOW, "model": "a", "eval_count": 10, "eval_ms": 100, "total_ms": 150},
            {"ts": NOW, "model": "a", "eval_count": 1000, "eval_ms": 20000, "total_ms": 21000},
            {"ts": NOW - 40 * 86400, "model": "viejo", "eval_count": 5, "eval_ms": 1, "total_ms": 1}]
    r = _build(usage=rows)
    assert [m["model"] for m in r["models"]] == ["a"] and r["models"][0]["tokens_out"] == 1010
    assert r["totals"]["tok_per_s"] == pytest.approx(50.2, abs=.1)  # la media de medias diría 75


def test_agent_run_fails_only_if_its_last_model_call_failed(tmp_path):
    st = AgentSpanStore(tmp_path / "a.db")
    llm = lambda ok: {"kind": "llm", "name": "m", "start_ms": 0, "ms": 5, "ok": ok}      # noqa: E731
    tool = {"kind": "tool", "name": "x", "start_ms": 0, "ms": 5, "ok": False}
    st.save(model="m", rounds=1, spans=[llm(False), llm(True), tool], total_ms=10, ts=NOW)
    st.save(model="m", rounds=1, spans=[llm(True), llm(False)], total_ms=10, ts=NOW + 1)
    assert [r["failed"] for r in st.turn_rows(NOW - 5)] == [1, 0]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from fastapi.testclient import TestClient

    from app import create_app
    with TestClient(create_app()) as c:
        yield c


def test_api_summary_survives_a_restart(client):
    from app.models.schemas import TraceRecord
    st = client.app.state.store
    ayer = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    asyncio.run(st.save(TraceRecord(request_id="r1", timestamp=ayer, latency_ms=1200, ttft_ms=300, success=True)))
    client.app.state.metrics = MetricsCollector()                   # como recién arrancada
    t = client.get("/api/metrics/summary?range=7d").json()["totals"]
    assert t["turns"] == 1 and t["p50_ms"] == 1200
    assert client.get("/api/metrics/summary?range=2y").status_code == 422


def test_chat_failure_counts_and_incognito_leaves_no_trace(client, monkeypatch):
    async def sin_ollama(_url):
        return None
    monkeypatch.setattr("app.ollama_resolver.resolve_ollama_url", sin_ollama)
    body = {"prompt": "hola", "stream": True}
    assert "ollama_offline" in client.post("/api/chat", json={**body, "incognito": True}).text
    assert client.get("/api/metrics/summary?range=24h").json()["totals"]["turns"] == 0
    assert "ollama_offline" in client.post("/api/chat", json=body).text
    r = client.get("/api/metrics/summary?range=24h").json()
    assert r["totals"]["errors"] == 1 and r["totals"]["success_pct"] == 0
    assert client.get("/api/metrics/query?metric=error_rate&range=24h").json()["meta"]["total"] == 100


def test_chat_usage_reaches_the_same_table_as_the_agent(tmp_path):
    from app.context.meter import ContextMeter
    m = ContextMeter(tmp_path / "context_metrics.db")
    antes = dict(m._ratios)
    meta = {"model_used": "q:4b", "latency_ms": 2500,
            "usage": {"prompt_eval_count": 900, "eval_count": 120, "eval_duration": 2_000_000_000, "total_duration": 2_400_000_000}}
    assert chat_record.record_usage(m, meta, 8192) is True
    row = m.recent(1)[0]
    assert (row["model"], row["num_ctx"], row["eval_count"], row["eval_ms"], row["total_ms"]) == ("q:4b", 8192, 120, 2000.0, 2400.0)
    assert m._ratios == antes                                       # no desajusta el estimador de tokens
    assert chat_record.record_usage(m, {"model_used": "x"}, 8192) is False


def test_recording_never_breaks_the_reply():
    asyncio.run(chat_record.record_failure(SimpleNamespace(), "auto"))


def test_memory_breakdown_adds_up_to_the_total(client):
    st = client.app.state.memory_store
    c = sqlite3.connect(st.db_path)
    cols = "id,content,category,source,importance,created_at,valid_until,embedding"
    for i, (cat, hasta) in enumerate([("fact", None), ("fact", "2026-01-01"), ("preference", None)]):
        c.execute(f"INSERT INTO memories({cols}) VALUES(?,?,?,?,?,?,?,?)", (f"m{i}", "dato", cat, "chat", .5, str(time.time()), hasta, b""))
    c.commit()
    c.close()
    s = st.get_stats()
    assert s["total"] == 2 and s["superseded"] == 1
    assert sum(s["by_category"].values()) == s["total"] == sum(s["by_source"].values())
    assert client.get("/api/components").json()["components"]["memory"]["metric_n"] == 2      # antes, siempre «0 recuerdos»


def _alertas(client, filas):
    """Guarda turnos del chat {minutos atrás, ms, éxito} y devuelve los títulos de las alertas activas."""
    from app.models.schemas import TraceRecord
    for i, (hace, ms, ok) in enumerate(filas):
        ts = (datetime.now(timezone.utc) - timedelta(minutes=hace)).isoformat()
        asyncio.run(client.app.state.store.save(TraceRecord(request_id=f"a{i}-{hace}", timestamp=ts, latency_ms=ms, success=ok)))
    client.app.state.metrics = MetricsCollector()                   # no dependen de la memoria: sobreviven a un reinicio
    return {a["title"]: a for a in client.get("/api/alerts").json()["alerts"]}


def test_alerts_fire_on_errors_and_on_slow_answers(client):
    al = _alertas(client, [(m, 45_000, True) for m in range(1, 7)] + [(m, 0, False) for m in range(7, 10)])
    assert al["Tasa de errores alta"]["metric"]["error_rate_pct"] == 33.3
    assert al["Latencia alta"]["metric"]["latency_ms"] == 45_000    # los fallos (0 ms) no abaratan la media
    client.put("/api/alerts/config", json={"error_rate_pct": 50, "latency_ms": 60_000})
    assert not {"Tasa de errores alta", "Latencia alta"} & {a["title"] for a in client.get("/api/alerts").json()["alerts"]}


@pytest.mark.parametrize("filas", [
    [(m, 2_000, True) for m in range(1, 8)],                        # todo va bien
    [(1, 90_000, True), (2, 0, False)],                             # dos turnos no son una tendencia
    [(120 + m, 90_000, m % 2 == 0) for m in range(8)],              # fue hace dos horas: ya no está activa
])
def test_alerts_stay_quiet_without_a_current_problem(client, filas):
    assert not {"Tasa de errores alta", "Latencia alta"} & set(_alertas(client, filas))


# ── Comparación con el periodo anterior e informe exportable ────────────────
def test_previous_period_has_the_same_length_and_needs_activity():
    inicio = bucket_starts("7d", NOW)[0]
    fila = lambda ts, ok=True: {"ts": ts, "latency_ms": 1000, "ttft_ms": 100, "success": ok}       # noqa: E731
    lejos = previous_since("7d", NOW) - 60
    r = _build(traces=[fila(NOW - 5), fila(inicio), fila(inicio - 1), fila(inicio - 2, False), fila(lejos)])
    assert r["totals"]["turns"] == 2 and r["previous"]["turns"] == 2 and r["previous"]["success_pct"] == 50
    assert inicio - previous_since("7d", NOW) == NOW - inicio
    assert _build(traces=[fila(NOW - 5), fila(lejos)])["previous"] is None
    assert _build(traces=[fila(NOW - 5), fila(inicio - 1)], capped=True)["previous"] is None        # historial recortado


def test_each_bar_carries_every_metric_and_gaps_stay_empty():
    r = _build(traces=[{"ts": NOW - 5, "latency_ms": 2000, "ttft_ms": 1, "success": True}],
               usage=[{"ts": NOW - 5, "model": "a", "eval_count": 100, "eval_ms": 2000, "total_ms": 2100}])
    hoy, ayer = r["series"][-1], r["series"][-2]
    assert (hoy["turns"], hoy["success_pct"], hoy["p50_ms"], hoy["tok_per_s"]) == (1, 100, 2000, 50)
    assert (ayer["turns"], ayer["success_pct"], ayer["p50_ms"], ayer["tok_per_s"]) == (0, None, None, None)


def _informe():
    inicio = bucket_starts("7d", NOW)[0]
    tr = [{"ts": NOW - 86400 * i - 60, "latency_ms": 1500, "ttft_ms": 200, "success": i != 2} for i in range(5)]
    us = [{"ts": NOW - 60, "model": m, "eval_count": 1200, "prompt_eval_count": 9000, "eval_ms": 40000, "total_ms": 41000}
          for m in ("gemma4:12b", "=HYPERLINK(\"http://x\")", "模型<b>&\x07")]
    return _build(traces=[*tr, {**tr[0], "ts": inicio - 60}], usage=us,
                  tools=[{"ts": NOW - 60, "tool": f"tool_{i}", "ms": 50, "ok": i % 7 > 0, "denied": False} for i in range(60)])


def _texto(blob, fmt):
    import io
    if fmt == "pdf":
        import pypdfium2
        return "\n".join(p.get_textpage().get_text_range() for p in pypdfium2.PdfDocument(blob))
    if fmt == "docx":
        from docx import Document
        d = Document(io.BytesIO(blob))
        return "\n".join([p.text for p in d.paragraphs] + [c.text for t in d.tables for r in t.rows for c in r.cells])
    from openpyxl import load_workbook
    return "\n".join(str(c.value) for ws in load_workbook(io.BytesIO(blob)) for r in ws.iter_rows() for c in r if c.value is not None)


@pytest.mark.parametrize("lang", sorted(TEXTS))
@pytest.mark.parametrize("fmt", sorted(report.FORMATS))
def test_report_opens_in_every_format_and_language(fmt, lang):
    texto = _texto(report.render(_informe(), fmt, lang, {"n": 3, "up": 2, "down": 1}), fmt)
    assert "gemma4:12b" in texto and "tool_59" in texto
    if lang != "zh" or fmt != "pdf":                                  # la fuente china del PDF no va incrustada
        assert TEXTS[lang]["title"].replace("’", "'") in texto.replace("’", "'")


@pytest.mark.parametrize("fmt", sorted(report.FORMATS))
def test_report_without_activity_does_not_fail(fmt):
    assert TEXTS["es"]["title"] in _texto(report.render(_build("24h"), fmt, "es"), fmt)


def test_excel_keeps_numbers_as_numbers_and_never_runs_a_name_as_formula():
    import io

    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(report.render(_informe(), "xlsx", "es")))
    assert wb.sheetnames == ["Resumen", "Actividad", "Modelos", "Herramientas"]
    assert wb["Resumen"]["B6"].value == 5 and len(wb["Actividad"]._charts) == 1
    celdas = [c for r in wb["Modelos"].iter_rows() for c in r]
    assert any(str(c.value).startswith("=HYPERLINK") for c in celdas) and all(c.data_type != "f" for c in celdas)


def test_report_texts_cover_the_same_keys():
    assert all(TEXTS[k].keys() == TEXTS["es"].keys() for k in TEXTS)
    assert report.content(_informe(), "xx")["lang"] == "en" and report.content(_informe(), "es-ES")["lang"] == "es"


def test_report_route_downloads_or_saves_and_rejects_bad_input(client, tmp_path):
    r = client.post("/api/metrics/report", json={"range": "7d", "format": "pdf", "lang": "es"})
    assert r.status_code == 200 and r.content.startswith(b"%PDF") and "Andromeda_informe_" in r.headers["content-disposition"]
    (tmp_path / "Downloads").mkdir(exist_ok=True)
    nombres = [client.post("/api/metrics/report", json={"range": "24h", "format": "docx", "lang": "en", "save": True}).json()["name"] for _ in range(2)]
    assert len(set(nombres)) == 2 and all((tmp_path / "Downloads" / n).stat().st_size > 5000 for n in nombres)     # no pisa el anterior
    assert client.post("/api/metrics/report", json={"format": "exe"}).status_code == 422
    assert client.post("/api/metrics/report", json={"range": "9y"}).status_code == 422
