"""CIERRE-B: el búfer de diagnóstico tenía tope por NÚMERO (40 000) pero no por memoria: con contenido activado (detail hasta 60 000 caracteres)
podía llegar a cientos de MB, y con la telemetría HTTP (cada sondeo es un evento) crecía durante cientos de turnos. Ahora también hay tope por bytes."""
from __future__ import annotations

import pytest

from app.observability import diagnostics as diag


@pytest.fixture()
def limpio(monkeypatch):
    monkeypatch.setattr(diag, "_enabled", True)
    monkeypatch.setattr(diag, "_to_file", lambda ev: None)
    diag.set_content_logging(True)
    diag.set_incognito(False)
    diag.clear()
    yield
    diag.clear()
    diag.set_content_logging(False)


def test_tope_por_bytes_descarta_los_mas_antiguos(limpio, monkeypatch):
    monkeypatch.setattr(diag, "_MAX_BYTES", 2 * 1024 * 1024)
    for i in range(200):
        diag.log("chat", f"e{i}", detail="x" * 50_000)          # ~50 KB cada uno → 10 MB sin tope
    st = diag.stats()
    assert st["approx_bytes"] <= 2 * 1024 * 1024 + 60_000
    assert 10 <= st["total"] < 80
    evs = diag.get_events()
    assert evs[-1]["event"] == "e199" and evs[0]["event"] != "e0"          # se conservan los recientes


def test_contabilidad_consistente_tras_clear_y_tope_por_numero(limpio, monkeypatch):
    monkeypatch.setattr(diag, "_MAX_EVENTS", 100)
    for i in range(350):
        diag.log("http", "get", detail="a")
    assert diag.stats()["total"] == 100
    assert len(diag._sizes) == len(diag._events) == 100 and diag._bytes == sum(diag._sizes)
    diag.clear()
    assert diag.stats()["total"] == 0 and diag._bytes == 0 and not diag._sizes


def test_sin_tope_por_bytes_si_es_cero(limpio, monkeypatch):
    monkeypatch.setattr(diag, "_MAX_BYTES", 0)
    for i in range(50):
        diag.log("chat", "e", detail="y" * 20_000)
    assert diag.stats()["total"] == 50
