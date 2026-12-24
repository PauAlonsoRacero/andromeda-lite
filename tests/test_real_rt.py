"""Estadística y utilidades del kit de pruebas reales (scripts/real/rt.py): valores conocidos."""
from __future__ import annotations

import json
import math

from scripts.real import rt


def test_wilson_valores_conocidos():
    lo, hi = rt.wilson(8, 10)
    assert abs(lo - 0.4902) < 1e-3 and abs(hi - 0.9433) < 1e-3
    lo, hi = rt.wilson(0, 10)
    assert lo == 0.0 and abs(hi - 0.2775) < 1e-3
    lo, hi = rt.wilson(10, 10)
    assert hi == 1.0 and abs(lo - 0.7225) < 1e-3
    assert rt.wilson(0, 0) == (0.0, 0.0)
    lo, hi = rt.wilson(50, 100)
    assert abs(lo - 0.4038) < 1e-3 and abs(hi - 0.5962) < 1e-3


def test_pctl_interpolacion():
    assert rt.pctl([1, 2, 3, 4], 50) == 2.5
    assert rt.pctl([10], 95) == 10
    assert rt.pctl([1, 2, 3, 4, 5], 0) == 1 and rt.pctl([1, 2, 3, 4, 5], 100) == 5
    assert abs(rt.pctl(list(range(1, 101)), 90) - 90.1) < 1e-9
    assert math.isnan(rt.pctl([], 50))


def test_bootstrap_determinista_y_razonable():
    xs = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
    a, b = rt.bootstrap_ci(xs, seed=3), rt.bootstrap_ci(xs, seed=3)
    assert a == b
    lo, hi = a
    assert lo < 5.5 < hi and 3.5 < lo and hi < 7.5
    assert rt.bootstrap_ci([4.0]) == (4.0, 4.0)
    assert rt.bootstrap_ci([7, 7, 7, 7]) == (7.0, 7.0)
    assert all(math.isnan(v) for v in rt.bootstrap_ci([]))
    lo2, hi2 = rt.bootstrap_ci(xs, stat=lambda v: sorted(v)[len(v) // 2], seed=1)
    assert 2 <= lo2 <= hi2 <= 10


def test_summ():
    s = rt.summ([1, 2, 3, 4, 5])
    assert s["n"] == 5 and s["media"] == 3 and s["min"] == 1 and s["max"] == 5 and s["p50"] == 3
    assert abs(s["sd"] - math.sqrt(2.5)) < 1e-9
    assert s["ic95"][0] <= 3 <= s["ic95"][1]
    assert rt.summ([])["n"] == 0
    assert rt.summ([None, float("nan"), 2])["n"] == 1


def test_parse_version():
    assert rt.parse_version("0.13.0") == (0, 13, 0)
    assert rt.parse_version("v0.12.11-rc1") == (0, 12, 11)
    assert rt.parse_version("") == (0, 0, 0)
    assert rt.parse_version("0.12.10") < rt.MIN_OLLAMA_LOGPROBS <= rt.parse_version("0.12.11")


def test_run_escribe_tres_ficheros(tmp_path):
    with rt.Run("demo", tmp_path, fake=True, seed=1) as run:
        run.meta(None, extra="x")
        run.case("a", ok=True, metrics={"t": 1.0}, raw="texto crudo", tags={"group": "g"})
        run.case("b", ok=False, metrics={"t": 3.0}, detail="falló", raw="otro")
        run.finding("alarma", "algo mal")
        run.summary({"k": 1})
    assert (tmp_path / "demo.jsonl").exists() and (tmp_path / "demo.summary.json").exists() and (tmp_path / "demo.md").exists()
    lines = [json.loads(x) for x in (tmp_path / "demo.jsonl").read_text().splitlines()]
    assert [x["case_id"] for x in lines] == ["a", "b"] and lines[0]["raw"] == "texto crudo"
    sm = json.loads((tmp_path / "demo.summary.json").read_text())
    assert sm["casos"] == 2 and sm["fallos"] == 1 and sm["k"] == 1 and sm["hallazgos"][0]["nivel"] == "alarma"
    md = (tmp_path / "demo.md").read_text()
    assert "Hallazgos y qué mejorar" in md and "algo mal" in md and "IC95" in md


def test_run_con_excepcion_deja_resultados(tmp_path):
    try:
        with rt.Run("boom", tmp_path) as run:
            run.case("a", ok=True)
            raise RuntimeError("x")
    except RuntimeError:
        pass
    assert "excepción" in (tmp_path / "boom.md").read_text()


def test_cliente_contra_servidor_falso():
    base, stop = rt.start_fake()
    try:
        c = rt.Ollama(base, 10)
        assert rt.parse_version(c.version()) >= rt.MIN_OLLAMA_LOGPROBS
        assert c.tags() and c.ps() == []
        r = c.chat("m1", [{"role": "user", "content": "uno dos tres " * 20}], stream=True)
        assert r["content"] and r["ttft_ms"] is not None and r["prompt_eval_count"] and r["gen_tps"]
        r2 = c.chat("m1", [{"role": "user", "content": "uno dos tres " * 20 + "cuatro"}])
        assert r2["prompt_eval_count"] < r["prompt_eval_count"]       # caché de prefijo del falso
    finally:
        stop()
