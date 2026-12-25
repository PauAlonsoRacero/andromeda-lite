"""R2 · cada módulo de decisiones del kit de pruebas reales corre en --fake (rápido) y deja los 3 ficheros de resultados."""
from __future__ import annotations

import importlib
import json
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT), str(ROOT / "backend")):
    if p not in sys.path:
        sys.path.insert(0, p)

MODS = ["decide_bank", "decide_calibrate", "decide_thresholds", "decide_robust", "decide_cascade"]


@pytest.mark.parametrize("nombre", MODS)
def test_modulo_fake(nombre, tmp_path):
    m = importlib.import_module(f"scripts.real.{nombre}")
    assert m.MODULE["name"] == nombre and {"profiles", "needs", "est_minutes", "help"} <= set(m.MODULE)
    t0 = time.process_time()  # tiempo de CPU: una pausa de la máquina no cuenta
    rc = m.main(["--fake", "--out", str(tmp_path)])
    assert rc == 0
    assert time.process_time() - t0 < 60
    for ext in ("jsonl", "summary.json", "md"):
        assert (tmp_path / f"{nombre}.{ext}").stat().st_size > 0
    s = json.loads((tmp_path / f"{nombre}.summary.json").read_text(encoding="utf-8"))
    assert s["meta"]["fake"] is True and s["casos"] > 0 and s["hallazgos"]
    md = (tmp_path / f"{nombre}.md").read_text(encoding="utf-8")
    assert "## Hallazgos y qué mejorar" in md and "MODO FAKE" in md
    lineas = [json.loads(x) for x in (tmp_path / f"{nombre}.jsonl").read_text(encoding="utf-8").splitlines()]
    crudos = [c["raw"] for c in lineas if isinstance(c.get("raw"), dict) and "logprobs" in c["raw"]]
    if nombre != "decide_robust":
        assert crudos and all(isinstance(c["logprobs"], dict) and c["logprobs"] for c in crudos[:50])     # logprobs crudos guardados


def test_contenido_clave(tmp_path):
    """Comprobaciones de fondo de bank / calibrate / thresholds / robust / cascade en un solo banco (más rápido)."""
    from scripts.real import decide_bank, decide_calibrate, decide_thresholds, decide_robust, decide_cascade
    sel = ["--fake", "--out", str(tmp_path), "--banks", "voz,herramienta"]
    for m in (decide_bank, decide_calibrate, decide_thresholds, decide_robust, decide_cascade):
        assert m.main(sel) == 0
    b = json.loads((tmp_path / "decide_bank.summary.json").read_text(encoding="utf-8"))
    a = [x for x in b["analisis"] if x["model"] == "fake-grande"][0]
    assert a["exactitud"]["lo"] < a["exactitud"]["p"] < a["exactitud"]["hi"] and a["logprobs_completos"]["p"] == 1.0
    assert a["exactitud"]["p"] > [x for x in b["analisis"] if x["model"] == "fake-peq"][0]["exactitud"]["p"] - 0.15
    c = json.loads((tmp_path / "decide_calibrate.summary.json").read_text(encoding="utf-8"))
    assert all(v["correcto"] for v in c["invalidacion"].values() if v["aplicable"]) and c["invalidacion"]
    assert all(len(v) == 64 or len(v) == 20 for v in c["hashes"].values())
    assert c["curvas_fiabilidad"]
    t = json.loads((tmp_path / "decide_thresholds.summary.json").read_text(encoding="utf-8"))
    assert {"0.9", "0.95", "0.99"} <= set(t["umbrales"][0]["objetivos"])
    r = json.loads((tmp_path / "decide_robust.summary.json").read_text(encoding="utf-8"))
    assert {e["n_opciones"] for e in r["escalas_opciones"]} == {5, 10, 20, 40}
    assert any(e["n_opciones"] == 40 and not e["jerarquico"] and e["exige_jerarquia"] for e in r["escalas_opciones"])
    k = json.loads((tmp_path / "decide_cascade.summary.json").read_text(encoding="utf-8"))
    assert set(k["recomendacion"]) == {"voz", "herramienta"}
