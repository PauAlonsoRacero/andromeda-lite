"""P40: dataset (≥ 120, es/en, 5 categorías, 10–30 turnos), runner sim, salidas y regla de regresión de 3 puntos."""
import json
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))
from eval import memory_eval as me  # noqa: E402


def test_dataset():
    c = me.load_set()
    assert len(c) >= 120
    assert {x["lang"] for x in c} == {"es", "en"} and {x["cat"] for x in c} == set(me.CATS)
    assert all(10 <= len(x["turns"]) <= 30 for x in c)
    assert me.build_set() == c                          # determinista: el archivo es el del generador


def test_lector_sim():
    caso = {"lang": "es", "cat": "temporal", "a": ["Lyon"], "needs": ["Vivo en Lyon"], "stale": ["Vivo en Oporto"], "trap": []}
    assert me.sim_reader(caso, "Vivo en Oporto") == "Oporto"
    assert me.sim_reader(caso, "Vivo en Lyon. Vivo en Oporto") == "Lyon"
    assert me.sim_reader(caso, "") == "no lo sé"
    assert me.correcto({"cat": "sin_recuerdo", "a": ["no lo sé"]}, "No lo sé, no me lo has dicho")


def test_salidas_y_regresion(tmp_path):
    assert me.main(["--limit", "15", "--out", str(tmp_path)]) == 0
    for ext in ("json", "md", "csv", "svg"):
        assert (tmp_path / f"memory-eval.{ext}").exists()
    r = json.loads((tmp_path / "memory-eval.json").read_text())
    assert set(r["resumen"]) == {f"{c}@{p}" for c in me.CONFIGS for p in me.PRESUPUESTOS}
    falsa = {"resumen": {"bloques@800": {"exactitud": 1.0}}}
    (tmp_path / "base.json").write_text(json.dumps(falsa))
    assert me.main(["--limit", "15", "--out", str(tmp_path), "--baseline", str(tmp_path / "base.json")]) == 1
