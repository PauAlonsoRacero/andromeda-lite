"""QA-08 · rendimiento: medición reproducible, presupuestos con margen SOBRE lo medido, ratchet de tamaños y no comparar equipos
distintos. Las cifras de tiempo dependen del equipo: se comparan solo con la misma huella de hardware."""
import copy
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import qa08_rendimiento as q  # noqa: E402

PASADA = {"arranque_ms": 1000.0, "reposo_mem_mb": 90.0, "reposo_cpu_pct": 1.0, "rutas": {"/api/health": {"p50_ms": 5.0, "p95_ms": 10.0}},
          "ttft_ms": {"p50": 60.0, "p95": 100.0, "n": 5}}
HW = {"sistema": "Linux", "arquitectura": "x86_64", "cpu": "CPU X", "nucleos_logicos": 2, "ram_gb": 8, "python": "3.12"}
HW["huella"] = q.huella(HW)


def _m(bundle=None, archivos=None):
    return {"hardware": HW, "tiempos": q.agregar([PASADA, {**PASADA, "arranque_ms": 1200.0}, {**PASADA, "arranque_ms": 1100.0}]),
            "bundle": bundle or {"js_total": 1000, "css_total": 100, "js_entrada": 50, "js_mayor": 400, "n_js": 3}, "archivos": archivos or {"a.py": 900}}


def test_agregar_usa_la_mediana_y_da_la_dispersion():
    t = q.agregar([PASADA, {**PASADA, "arranque_ms": 1200.0}, {**PASADA, "arranque_ms": 1100.0}])
    assert t["arranque_ms"] == 1100.0 and t["repeticiones"] == 3 and t["dispersion_cv"]["arranque"] > 0
    assert t["ttft_ms"]["p95"] == 100.0


def test_los_presupuestos_se_fijan_con_margen_sobre_lo_medido():
    m = _m()
    p = q.presupuestos_desde(m)
    assert p["tiempos"]["arranque_ms"] == round(1100 * q.MARGEN["arranque_ms"]) > 1100
    assert p["tiempos"]["reposo_mem_mb"] > m["tiempos"]["reposo_mem_mb"]
    assert p["bundle_bytes"]["js_total"] == round(1000 * q.MARGEN["bundle_bytes"]) and "n_js" not in p["bundle_bytes"]
    assert p["hardware"]["huella"] == HW["huella"] and p["medicion_de_partida"]["repeticiones"] == 3


def test_otro_equipo_no_se_compara_pero_los_tamanos_si():
    p = q.presupuestos_desde(_m())
    otro = {**HW, "cpu": "CPU Y", "nucleos_logicos": 16}
    otro["huella"] = q.huella(otro)
    lento = copy.deepcopy(_m()["tiempos"])
    lento["arranque_ms"] = 99999
    fallos, omit = q.comparar_tiempos(p, otro, lento)
    assert fallos == [] and "hardware distinto" in omit
    fallos, omit = q.comparar_tiempos(p, HW, lento)
    assert omit is None and any("arranque_ms" in f for f in fallos)
    assert q.comparar_tamanos(p, {"js_total": 10**9}, {"a.py": 900}) != []                       # los tamaños no dependen del equipo


def test_ratchet_de_bundle_y_archivos():
    p = q.presupuestos_desde(_m())
    ok = {"js_total": 1000, "css_total": 100, "js_entrada": 50, "js_mayor": 400}
    assert q.comparar_tamanos(p, ok, {"a.py": 900}) == []
    assert any("js_entrada" in f for f in q.comparar_tamanos(p, {**ok, "js_entrada": 60}, {"a.py": 900}))
    assert any("a.py" in f for f in q.comparar_tamanos(p, ok, {"a.py": 950}))
    assert any("archivo nuevo" in f for f in q.comparar_tamanos(p, ok, {"a.py": 900, "b.py": 1200}))


def test_update_no_sube_presupuestos_sin_motivo():
    previo = q.presupuestos_desde(_m())
    mayor = q.presupuestos_desde(_m(bundle={"js_total": 2000, "css_total": 100, "js_entrada": 50, "js_mayor": 400, "n_js": 3}))
    assert q.aplicar_ratchet(mayor, previo, None) and q.aplicar_ratchet(mayor, previo, "migración a X") == []
    menor = q.presupuestos_desde(_m(bundle={"js_total": 500, "css_total": 100, "js_entrada": 50, "js_mayor": 400, "n_js": 3}))
    assert q.aplicar_ratchet(menor, previo, None) == []                                          # bajar siempre se puede


def test_primer_token_ignora_el_fragmento_vacio_de_arranque():
    assert not q.primer_token('data: {"content": "", "is_final": false}') and not q.primer_token("data: [DONE]") and not q.primer_token("")
    assert q.primer_token('data: {"content": "hola"}')


def test_huella_depende_del_equipo_no_de_python():
    assert q.huella({**HW, "python": "3.9"}) == HW["huella"] and q.huella({**HW, "ram_gb": 16}) != HW["huella"]


def test_presupuestos_en_ci_tamanos_dentro_de_presupuesto():
    """Presupuestos en CI: el bundle construido y los archivos grandes no superan config/perf_budgets.json."""
    pres = json.loads(q.BUDGETS.read_text(encoding="utf-8"))
    assert pres["version"] == q.VERSION and pres["hardware"]["huella"] and pres["medicion_de_partida"]["repeticiones"] >= 3
    if not (q.DIST / "index.html").exists():
        pytest.skip("falta frontend/dist")
    assert q.comparar_tamanos(pres, q.medir_bundle(), q.medir_archivos()) == []


def test_medicion_real_es_reproducible():
    pytest.importorskip("psutil"), pytest.importorskip("httpx")
    a, b = (q.medir_una(n_rutas=5, reposo_s=1.0, n_ttft=2) for _ in range(2))
    assert a["arranque_ms"] > 0 and a["ttft_ms"]["p50"] and set(a["rutas"]) == set(q.RUTAS)
    assert abs(a["reposo_mem_mb"] - b["reposo_mem_mb"]) / b["reposo_mem_mb"] < 0.35          # memoria estable entre pasadas
    assert q.hardware()["huella"] == q.hardware()["huella"]
