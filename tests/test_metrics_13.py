"""1.3 — contrato /api/metrics y funciones puras de consulta."""
import sqlite3
import time

import pytest

from app.metrics.query import METRICS, catalog, group_rows, parse_ts, percentile, pick_bucket, query_metric


def test_percentile_interpolates_and_handles_empty():
    assert percentile([], .5) is None
    assert percentile([7], .95) == 7
    assert percentile([1, 2, 3, 4], .5) == 2.5
    assert percentile([10, 20, 30, 40, 50], .95) == pytest.approx(48)


def test_pick_bucket_keeps_points_bounded():
    for r in (3600, 86400, 7 * 86400, 30 * 86400):
        assert r / pick_bucket(r) <= 120


def test_parse_ts_accepts_epoch_iso_and_z():
    assert parse_ts(100) == 100.0
    assert parse_ts("2026-10-20T00:00:00Z") == parse_ts("2026-10-20T00:00:00+00:00")
    assert parse_ts("2026-10-20 00:00:00") == parse_ts("2026-10-20T00:00:00Z")
    assert parse_ts("basura") is None and parse_ts(None) is None


def _rows(now, n=30, step=60, total_ms=1000):
    return [{"ts": now - i * step, "model": "a" if i % 2 else "b", "num_ctx": 4096, "prompt_eval_count": 1000,
             "eval_count": 100, "eval_ms": 2000.0, "total_ms": total_ms + i, "load_ms": 0, "truncated": 0}
            for i in range(n)]


def test_empty_buckets_are_omitted_not_zero():
    now = 1_000_000.0
    rows = [{"ts": now - 10, "eval_count": 5}, {"ts": now - 3000, "eval_count": 7}]
    out = query_metric("tokens_out", rows, 3600, 60, now)
    assert len(out["series"]) == 2          # no 58 ceros intermedios
    assert out["meta"]["n"] == 2 and out["meta"]["low_sample"] is True


def test_rows_outside_range_are_ignored():
    now = 1_000_000.0
    out = query_metric("tokens_out", [{"ts": now - 99999, "eval_count": 5}], 3600, 60, now)
    assert out["series"] == [] and out["meta"]["n"] == 0 and out["meta"]["total"] is None


def test_tok_per_s_and_context_fill_values():
    now = 1_000_000.0
    rows = _rows(now)
    assert query_metric("tok_per_s", rows, 3600, 3600, now)["meta"]["total"] == pytest.approx(50.0)   # 100 tok / 2 s
    assert query_metric("context_fill", rows, 3600, 3600, now)["meta"]["total"] == pytest.approx(1000 / 4096 * 100, rel=1e-3)


def test_error_rate_percentage():
    now = 1_000_000.0
    rows = [{"ts": now - i, "success": i % 4 != 0} for i in range(20)]
    assert query_metric("error_rate", rows, 3600, 3600, now)["meta"]["total"] == 25.0


def test_low_sample_flag_flips_at_threshold():
    now = 1_000_000.0
    assert query_metric("latency_p95", _rows(now, 19), 3600, 3600, now)["meta"]["low_sample"] is True
    assert query_metric("latency_p95", _rows(now, 20), 3600, 3600, now)["meta"]["low_sample"] is False


def test_catalog_is_consistent_with_metrics():
    ids = {m["id"] for m in catalog()}
    assert ids == set(METRICS)
    assert all(m["unit"] and m["question"] for m in catalog())


def test_group_rows():
    g = group_rows([{"model": "a"}, {"model": "b"}, {"model": "a"}, {}], "model")
    assert {k: len(v) for k, v in g.items()} == {"a": 2, "b": 1, "—": 1}


# ── API ────────────────────────────────────────────────────────────────────
@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from fastapi.testclient import TestClient

    from app import create_app
    with TestClient(create_app()) as c:
        yield c, tmp_path


def _seed_usage(path, now):
    c = sqlite3.connect(path / "context_metrics.db")
    c.execute("""CREATE TABLE IF NOT EXISTS usage(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, model TEXT, num_ctx INTEGER,
        prompt_eval_count INTEGER, eval_count INTEGER, prompt_chars INTEGER, lang TEXT,
        total_ms REAL, load_ms REAL, prompt_eval_ms REAL, eval_ms REAL, truncated INTEGER, cached_hint INTEGER)""")
    for i in range(25):
        c.execute("INSERT INTO usage(ts,model,num_ctx,prompt_eval_count,eval_count,total_ms,load_ms,eval_ms,truncated) VALUES(?,?,?,?,?,?,?,?,?)",
                  (now - i * 30, "m1" if i % 2 else "m2", 4096, 800, 80, 1500 + i, 0, 1600, 0))
    c.commit()
    c.close()


def test_api_catalog_and_validation(client):
    c, _ = client
    r = c.get("/api/metrics/catalog")
    assert r.status_code == 200 and any(m["id"] == "latency_p95" for m in r.json()["metrics"])
    assert c.get("/api/metrics/query?metric=nope").status_code == 404
    assert c.get("/api/metrics/query?metric=requests&range=2y").status_code == 422
    assert c.get("/api/metrics/query?metric=requests&group=foo").status_code == 422


def test_api_query_without_data_is_empty_not_fake(client):
    c, _ = client
    j = c.get("/api/metrics/query?metric=latency_p95&range=24h").json()
    assert j["series"] == [] and j["meta"]["n"] == 0


def test_api_query_with_seeded_usage_and_group(client):
    c, tmp = client
    _seed_usage(tmp, time.time())
    j = c.get("/api/metrics/query?metric=tokens_out&range=1h").json()
    assert j["meta"]["n"] == 25 and j["meta"]["total"] == 25 * 80
    g = c.get("/api/metrics/query?metric=latency_p50&range=1h&group=model").json()
    assert set(g["groups"]) == {"m1", "m2"} and g["unit"] == "ms"
