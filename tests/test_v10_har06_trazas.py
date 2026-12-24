"""HAR-06 — trazas saneadas: por defecto sin contenido, retención configurable y exportación saneada."""
import json
from pathlib import Path
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from app.models.schemas import TraceRecord
from app.observability import store as st

CANARIO = "CANARIO-HAR06-7f3a"
SECRETO = "sk-ant-api03-" + "A" * 40


def _rec(**kw):
    base = dict(request_id="r1", prompt_preview=f"hola {CANARIO} {SECRETO}", success=False,
                error=f"fallo leyendo {Path.home()}/x {SECRETO}", routing_reasoning=f"porque {CANARIO}",
                spans=[{"name": "executor", "duration_ms": 12, "attributes": {"model": "qwen3:8b", "prompt": CANARIO,
                        "tool_args": {"q": CANARIO}, "output_text": CANARIO, "tokens": 40}}])
    base.update(kw)
    return TraceRecord(**base)


@pytest.fixture
def ts(tmp_path, monkeypatch):
    monkeypatch.setattr(st, "trace_policy", lambda: {"content": False, "limit": 200, "days": 30})
    s = st.TraceStore(str(tmp_path / "traces.db"))
    s._create_tables()
    return s


def _dump(path):
    con = sqlite3.connect(path)
    try:
        return json.dumps(con.execute("SELECT * FROM traces").fetchall())
    finally:
        con.close()


def test_defecto_sin_contenido_en_disco(ts):
    ts._insert_trace(_rec())
    raw = _dump(ts.db_path)
    assert CANARIO not in raw and SECRETO not in raw
    assert "qwen3:8b" in raw and "executor" in raw          # la estructura sí se guarda


def test_el_flag_viene_apagado():
    from app.core.flags import _DEFAULTS
    assert _DEFAULTS["andromeda_trace_content"] is False


def test_con_contenido_se_guarda_el_texto_pero_nunca_secretos(ts, monkeypatch):
    monkeypatch.setattr(st, "trace_policy", lambda: {"content": True, "limit": 200, "days": 30})
    ts._insert_trace(_rec())
    raw = _dump(ts.db_path)
    assert CANARIO in raw and SECRETO not in raw and str(Path.home()) + "/x" not in raw


def test_retencion_por_edad_y_por_numero(ts, monkeypatch):
    viejo = (datetime.now(timezone.utc) - timedelta(days=40)).isoformat()
    ts._insert_trace(_rec(request_id="viejo", timestamp=viejo))
    ts._insert_trace(_rec(request_id="nuevo"))
    raw = _dump(ts.db_path)
    assert "viejo" not in raw and "nuevo" in raw
    monkeypatch.setattr(st, "trace_policy", lambda: {"content": False, "limit": 2, "days": 0})
    for i in range(5):
        ts._insert_trace(_rec(request_id=f"n{i}"))
    con = sqlite3.connect(ts.db_path)
    assert con.execute("SELECT COUNT(*) FROM traces").fetchone()[0] == 2
    con.close()


def test_exportacion_saneada_aunque_se_guardara_contenido():
    out = st.sanitize(_rec().model_dump(), keep_content=False)
    assert CANARIO not in json.dumps(out) and SECRETO not in json.dumps(out)


def test_ruta_export_responde_sin_canarios(shared_client):
    client = shared_client
    r = client.get("/api/traces/export")
    assert r.status_code in (200, 404)
    if r.status_code == 200:
        body = r.json()
        assert body["sanitized"] is True and body["content_included"] is False
        assert CANARIO not in r.text


def test_ajuste_de_retencion_existe():
    from app.config import Settings
    assert Settings.model_fields["trace_retention_days"].default == 30
