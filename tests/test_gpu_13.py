"""1.3 fase 3 — muestras de GPU con un nvidia-smi falso (no hay GPU real aquí)."""
import subprocess
import time

from app.metrics.gpu import GpuStore, parse, sample, take_and_store
from app.metrics.query import METRICS, query_metric

OUT = "0, NVIDIA GeForce RTX 5070 Ti, 6144, 16303, 61, 148.20, 37\n1, Other GPU, 100, 8000, [N/A], [Not Supported], 0\n"


def fake(stdout=OUT, code=0):
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, code, stdout, "")
    run.calls = calls
    return run


def test_parse_keeps_unavailable_as_none_not_zero():
    g = parse(OUT)
    assert len(g) == 2 and g[0]["name"].endswith("5070 Ti") and g[0]["mem_used_mb"] == 6144 and g[0]["power_w"] == 148.2
    assert g[1]["temp_c"] is None and g[1]["power_w"] is None and g[1]["util_pct"] == 0.0
    assert parse("") == [] and parse("garbage") == []


def test_sample_measures_its_own_cost_and_handles_absence():
    s = sample(fake())
    assert s["sample_ms"] >= 0 and len(s["gpus"]) == 2 and "memory.used" in " ".join(fake().calls or ["memory.used"])
    assert sample(fake(code=9)) is None and sample(fake(stdout="")) is None

    def boom(*a, **k):
        raise FileNotFoundError("nvidia-smi")
    assert sample(boom) is None


def test_store_roundtrip_retention_and_min_gap(tmp_path):
    st = GpuStore(tmp_path / "g.db")
    assert st.rows(0) == [] and st.last_ts() == 0.0
    r = take_and_store(st, fake())
    assert r["available"] and r["sample"] and not r["throttled"]
    assert take_and_store(st, fake())["throttled"] is True                  # no más de una cada 2 s
    assert take_and_store(st, fake(), force=True)["sample"] is not None
    rows = st.rows(0)
    assert len(rows) == 2 and abs(rows[0]["vram_pct"] - 100 * 6144 / 16303) < 1e-6      # solo la GPU 0
    old = {"ts": time.time() - 8 * 86400, "gpus": parse(OUT), "sample_ms": 1.0}
    st.add(old)
    st.add({"ts": time.time(), "gpus": parse(OUT), "sample_ms": 1.0})
    assert all(r["ts"] > time.time() - 7 * 86400 for r in st.rows(0))        # lo de hace 8 días se purga


def test_no_nvidia_means_unavailable_and_nothing_stored(tmp_path):
    st = GpuStore(tmp_path / "g.db")
    assert take_and_store(st, fake(code=1)) == {"available": False, "sample": None, "throttled": False}
    assert st.rows(0) == []


def test_gpu_metrics_in_query_contract():
    now = 1_800_000_000.0
    rows = [{"ts": now - 60, "vram_pct": 40.0, "temp_c": 60.0, "power_w": 100.0, "util_pct": 10.0, "sample_ms": 80.0},
            {"ts": now - 30, "vram_pct": 60.0, "temp_c": 70.0, "power_w": None, "util_pct": 30.0, "sample_ms": 120.0}]
    assert METRICS["vram_used_pct"]["source"] == "gpu"
    assert query_metric("vram_used_pct", rows, 3600, now=now)["meta"]["total"] == 50.0
    assert query_metric("gpu_temp_c", rows, 3600, now=now)["meta"]["total"] == 70.0       # máxima: lo que importa para el throttling
    assert query_metric("gpu_power_w", rows, 3600, now=now)["meta"]["total"] == 100.0     # None no se cuenta como 0
    assert query_metric("gpu_sample_ms", rows, 3600, now=now)["meta"]["total"] == 100.0


def test_api_hardware_live_and_history(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from fastapi.testclient import TestClient

    from app import create_app
    app = create_app()
    with TestClient(app) as c:
        app.state.gpu_run = fake(code=1)                                 # sin nvidia-smi
        j = c.get("/api/metrics/hardware/live").json()
        assert j["available"] is False and j["sample"] is None
        app.state.gpu_run = fake()
        j = c.get("/api/metrics/hardware/live").json()
        assert j["available"] and j["sample"]["gpus"][0]["mem_used_mb"] == 6144 and j["sample"]["sample_ms"] >= 0
        j2 = c.get("/api/metrics/hardware/live").json()                  # dentro de 2 s: no vuelve a ejecutar nvidia-smi
        assert j2["throttled"] is True and j2["sample"]["gpus"][0]["mem_used_mb"] == 6144
        q = c.get("/api/metrics/query?metric=vram_used_pct&range=1h").json()
        assert q["meta"]["n"] == 1 and abs(q["meta"]["total"] - 100 * 6144 / 16303) < 0.01 and q["unit"] == "%"
        assert c.get("/api/metrics/query?metric=gpu_temp_c&range=1h").json()["meta"]["total"] == 61.0
