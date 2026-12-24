"""Widgets de memoria y disco: lectura en vivo (psutil falso, carpetas reales)."""
import os
from types import SimpleNamespace

from app.metrics import system as sysm


def fake_ps(**kw):
    ps = SimpleNamespace(
        virtual_memory=lambda: SimpleNamespace(total=16 * 2**30, available=4 * 2**30, percent=75.0),
        swap_memory=lambda: SimpleNamespace(total=2**30, percent=10.0),
        disk_usage=lambda p: SimpleNamespace(total=500 * 2**30, free=50 * 2**30, percent=90.0),
        Process=lambda: SimpleNamespace(memory_info=lambda: SimpleNamespace(rss=300 * 2**20)))
    for k, v in kw.items():
        setattr(ps, k, v)
    return ps


def test_dir_size_cuenta_sin_seguir_enlaces(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "x.bin").write_bytes(b"1" * 100)
    (tmp_path / "y.bin").write_bytes(b"1" * 50)
    fuera = tmp_path.parent / "fuera_enlace"
    fuera.mkdir(exist_ok=True); (fuera / "grande.bin").write_bytes(b"1" * 10_000)
    try:
        os.symlink(fuera, tmp_path / "enlace")
    except OSError:
        pass
    r = sysm.dir_size(tmp_path)
    assert r == {"bytes": 150, "files": 2, "partial": False}


def test_dir_size_tope(tmp_path):
    for i in range(10):
        (tmp_path / f"{i}.t").write_text("x")
    r = sysm.dir_size(tmp_path, max_files=4)
    assert r["partial"] is True and r["files"] == 4


def test_cache_de_tamanos(tmp_path):
    (tmp_path / "a").write_bytes(b"1" * 10)
    sysm._cache.clear()
    assert sysm.cached_dir_size(tmp_path, now=100.0)["bytes"] == 10
    (tmp_path / "b").write_bytes(b"1" * 10)
    assert sysm.cached_dir_size(tmp_path, now=150.0)["bytes"] == 10          # dentro de los 2 min: no recorre otra vez
    assert sysm.cached_dir_size(tmp_path, now=250.0)["bytes"] == 20
    assert sysm.cached_dir_size(tmp_path / "no-existe") is None


def test_sample_con_psutil_falso(tmp_path):
    sysm._cache.clear()
    s = sysm.sample(tmp_path, models_dir=tmp_path / "nada", psutil_mod=fake_ps(), facts=7)
    assert s["ram"] == {"total": 16 * 2**30, "available": 4 * 2**30, "used_pct": 75.0}
    assert s["disk"]["free_pct"] == 10.0 and s["swap"]["used_pct"] == 10.0 and s["process_rss"] == 300 * 2**20
    assert s["models"] is None and s["facts"] == 7 and s["sample_ms"] >= 0


def test_lo_que_falla_es_none_no_cero(tmp_path):
    def boom(*a, **k):
        raise OSError("sin permiso")
    s = sysm.sample(tmp_path, psutil_mod=fake_ps(virtual_memory=boom, disk_usage=boom, swap_memory=boom), models_dir=tmp_path / "x")
    assert s["ram"] is None and s["disk"] is None and s["swap"] is None
    sin_swap = sysm.sample(tmp_path, psutil_mod=fake_ps(swap_memory=lambda: SimpleNamespace(total=0, percent=0.0)), models_dir=tmp_path / "x")
    assert sin_swap["swap"] == {"total": 0, "used_pct": None}


def test_ruta_real(tmp_path, monkeypatch):
    from tests.test_desktop_path import _client
    with _client(tmp_path, monkeypatch) as c:
        j = c.get("/api/metrics/system/live").json()
        assert j["ram"]["used_pct"] >= 0 and j["disk"]["total"] > 0 and "loaded" in j and "data" in j
