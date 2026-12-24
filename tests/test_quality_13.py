"""1.3 fase 4 — calidad percibida con intervalo de Wilson y «no hay votos suficientes»."""
import time

import pytest

from app.metrics.quality import MIN_LABELS, dedupe, report, wilson


def test_wilson_known_values_and_edges():
    lo, hi = wilson(50, 100)                      # valor de referencia: ≈ [0,404 ; 0,596]
    assert abs(lo - 0.4038) < 0.001 and abs(hi - 0.5962) < 0.001
    lo, hi = wilson(2, 2)                         # «100 %» con 2 votos NO es certeza
    assert 0.3 < lo < 0.4 and hi == pytest.approx(1.0, abs=1e-9)
    assert wilson(0, 0) is None
    lo, hi = wilson(0, 10)
    assert lo == 0.0 and hi < 0.35
    assert wilson(100, 200)[1] - wilson(100, 200)[0] < wilson(10, 20)[1] - wilson(10, 20)[0]    # más votos, intervalo más estrecho


def test_dedupe_keeps_latest_vote_per_response():
    recent = [{"request_id": "a", "positive": False}, {"request_id": "a", "positive": True}, {"request_id": "b", "positive": True},
              {"request_id": "", "positive": True}, {"request_id": "", "positive": True}]
    d = dedupe(recent)
    assert [x["positive"] for x in d] == [False, True, True, True]       # a: se queda el último voto (el primero de la lista)


def _votes(up, down, model="m", at=None):
    at = at or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    return [{"request_id": f"u{i}{model}", "positive": True, "model": model, "at": at} for i in range(up)] + \
           [{"request_id": f"d{i}{model}", "positive": False, "model": model, "at": at} for i in range(down)]


def test_report_flags_not_enough_labels():
    r = report(_votes(2, 0))
    assert r["overall"]["n"] == 2 and r["overall"]["enough"] is False and r["overall"]["rate"] == 100.0
    assert r["overall"]["ci"][0] < 50                        # el intervalo delata que 2 votos no bastan
    r = report(_votes(MIN_LABELS, 10))
    assert r["overall"]["enough"] is True and r["overall"]["n"] == MIN_LABELS + 10


def test_report_by_model_and_range():
    old = _votes(5, 5, "viejo", at="2020-01-01T00:00:00Z")
    r = report(_votes(8, 2, "a") + _votes(1, 3, "b") + old, since=time.time() - 86400)
    assert {m["model"]: m["n"] for m in r["models"]} == {"a": 10, "b": 4}          # lo antiguo queda fuera del periodo
    assert r["models"][0]["model"] == "a" and r["models"][0]["rate"] == 80.0
    assert len(r["daily"]) == 1 and r["daily"][0]["n"] == 14
    assert report([])["overall"] == {"n": 0, "up": 0, "down": 0, "rate": None, "ci": None, "enough": False}


def test_api_quality(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from fastapi.testclient import TestClient

    from app import create_app
    app = create_app()
    with TestClient(app) as c:
        j = c.get("/api/metrics/quality").json()
        assert j["overall"]["n"] == 0 and j["overall"]["enough"] is False and j["min_labels"] == MIN_LABELS
        for i in range(3):
            c.post("/api/feedback", json={"request_id": f"r{i}", "positive": i != 2, "model": "m1"})
        c.post("/api/feedback", json={"request_id": "r0", "positive": False, "model": "m1"})     # cambia de opinión: cuenta el último
        j = c.get("/api/metrics/quality?range=24h").json()
        assert j["overall"]["n"] == 3 and j["overall"]["up"] == 1 and j["overall"]["enough"] is False
        assert j["models"][0]["model"] == "m1" and j["limit_note"] is False
        assert c.get("/api/metrics/quality?range=9y").status_code == 422
