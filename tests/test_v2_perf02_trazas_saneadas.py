"""V2-PERF-02: redacción ANTES de persistir también por clave sensible, en campos de texto libre y con incógnito.
Canarios ficticios (nada real)."""
import json
import sqlite3
from pathlib import Path

import pytest

from app.models.schemas import TraceRecord
from app.observability import store as st

SECRETO_SIN_FORMA = "hunter2-CANARIO-PERF02"
CANARIO = "CANARIO-PERF02-contenido"


@pytest.fixture
def ts(tmp_path, monkeypatch):
    monkeypatch.setattr(st, "trace_policy", lambda: {"content": True, "limit": 200, "days": 30})
    s = st.TraceStore(str(tmp_path / "t.db"))
    s._create_tables()
    return s


def _dump(path):
    con = sqlite3.connect(path)
    try:
        return json.dumps(con.execute("SELECT * FROM traces").fetchall())
    finally:
        con.close()


def test_claves_sensibles_se_omiten_aun_con_contenido_activado(ts):
    rec = TraceRecord(request_id="r", spans=[{"name": "s", "attributes": {
        "password": SECRETO_SIN_FORMA, "Authorization": SECRETO_SIN_FORMA, "api_key": SECRETO_SIN_FORMA,
        "headers": {"cookie": SECRETO_SIN_FORMA}, "model": "m"}}])
    ts._insert_trace(rec)
    raw = _dump(ts.db_path)
    assert SECRETO_SIN_FORMA not in raw and "model" in raw


def test_texto_libre_de_degradacion_y_estrategia_se_sanea(ts):
    rec = TraceRecord(request_id="r", degradation_reason=f"falló en {Path.home()}/proyecto con sk-ant-api03-{'B' * 40}",
                      strategy="single")
    ts._insert_trace(rec)
    raw = _dump(ts.db_path)
    assert str(Path.home()) + "/proyecto" not in raw and "B" * 40 not in raw


def test_incognito_no_guarda_contenido_aunque_el_flag_lo_permita(ts):
    from app.observability import diagnostics as dg
    import asyncio

    async def main():
        dg.set_incognito(True)
        await ts.save(TraceRecord(request_id="r", prompt_preview=CANARIO, routing_reasoning=CANARIO,
                                  spans=[{"name": "s", "attributes": {"prompt": CANARIO}}]))
    asyncio.run(main())
    assert CANARIO not in _dump(ts.db_path)
