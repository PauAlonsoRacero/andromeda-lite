"""P43: runner común con proveedor simulado y un grader de cada tipo. No mide modelos."""
import json

import pytest

from eval.runner import calibrate, compare, pass_at_k, pass_hat_k, run_suite, wilson
from eval.runner.core import Task, validate_task
from eval.runner.loaders import import_cli_suite, import_golden_set, load_suites
from eval.runner.providers import SimProvider


def _t(**kw):
    base = {"id": "t1", "prompt": "p", "graders": [{"tipo": "code", "checks": [{"text_contains": "ok"}]}], "sim": {"text": "ok"}}
    base.update(kw)
    return Task.from_dict(base, "s")


def test_grader_de_codigo_mira_el_estado_final_y_puede_fallar():
    bien = _t(graders=[{"tipo": "code", "checks": [{"file_exists": "a.txt"}]}], sim={"archivos": {"a.txt": "x"}})
    mal = _t(id="t2", graders=[{"tipo": "code", "checks": [{"file_exists": "a.txt"}]}], sim={"text": "dije que lo hice"})
    r = run_suite([bien, mal], SimProvider(), trials=2)
    assert [t["pass_rate"] for t in r["tasks"]] == [1.0, 0.0]


def test_entorno_limpio_por_trial():
    t = _t(entorno={"archivos": {"b.md": "orig"}}, graders=[{"tipo": "code", "checks": [{"unchanged": "b.md"}]}],
           sim={"archivos": {"b.md": "cambiado"}})
    r = run_suite([t], SimProvider(), trials=3)
    assert r["tasks"][0]["aciertos"] == 0 and r["tasks"][0]["decididos"] == 3


def test_juez_de_modelo_y_juez_caido():
    t = _t(graders=[{"tipo": "model", "rubrica": "r"}], sim={"text": "x", "juez": False})
    assert run_suite([t], SimProvider(), trials=1)["tasks"][0]["pass_rate"] == 0.0
    sin = _t(id="t3", graders=[{"tipo": "model", "rubrica": "r"}], sim={"text": "x"})
    r = run_suite([sin], SimProvider(), trials=1)["tasks"][0]
    assert r["pass_rate"] is None and r["decididos"] == 0           # sin juez no se aprueba ni se suspende


def test_grader_humano_queda_pendiente_y_usa_etiquetas():
    t = _t(graders=[{"tipo": "human", "pregunta": "¿bien?"}])
    r = run_suite([t], SimProvider(), trials=2)
    assert len(r["pendientes_humanos"]) == 2 and r["tasks"][0]["decididos"] == 0
    r2 = run_suite([t], SimProvider(), trials=2, labels={"t1#0": True, "t1#1": False})
    assert r2["tasks"][0]["aciertos"] == 1 and r2["pendientes_humanos"] == []


def test_fallo_de_infraestructura_no_cuenta_como_fallo_del_modelo():
    r = run_suite([_t(sim={"error": "ollama caído"})], SimProvider(), trials=2)
    assert r["tasks"][0]["errores"] == 2 and r["tasks"][0]["decididos"] == 0


def test_ambigua_cuando_graders_discrepan():
    t = _t(graders=[{"tipo": "code", "checks": [{"text_contains": "ok"}]}, {"tipo": "model", "rubrica": "r"}],
           sim={"text": "ok", "juez": False})
    assert run_suite([t], SimProvider(), trials=1)["summary"]["ambiguas"] == ["t1"]


def test_metricas():
    assert pass_at_k(3, 1, 1) == pytest.approx(1 / 3)
    assert pass_at_k(3, 0, 1) == 0 and pass_at_k(3, 3, 3) == 1
    assert pass_hat_k(3, 2, 3) == 0 and pass_hat_k(3, 3, 3) == 1
    lo, hi = wilson(36, 36)
    assert hi == 1.0 and 0.9 < lo < 1.0


def test_comparacion_y_saturacion():
    base = {"tasks": [{"id": "a", "pass_rate": 1.0}, {"id": "b", "pass_rate": 0.3}]}
    act = {"tasks": [{"id": "a", "pass_rate": 0.6}, {"id": "b", "pass_rate": 0.9}, {"id": "c", "pass_rate": 0.0}]}
    c = compare(act, base)
    assert [r["id"] for r in c["regresiones"]] == ["a"] and [m["id"] for m in c["mejoras"]] == ["b"]
    r = run_suite([_t()], SimProvider(), trials=3)
    assert r["summary"]["saturada"] is True and r["medicion_real"] is False


def test_calibracion_del_juez():
    h = {f"k{i}": i % 2 == 0 for i in range(60)}
    m = dict(h) | {"k1": True, "k3": True}
    c = calibrate(m, h)
    assert c["n"] == 60 and c["ok"] is True and c["acuerdo"] > 0.95
    assert calibrate(m, {"k0": True})["ok"] is False


def test_validacion_de_tareas():
    assert validate_task({"id": "x", "prompt": "p", "graders": []})
    assert validate_task({"id": "x", "prompt": "p", "graders": [{"tipo": "code", "checks": [{"inventada": 1}]}]})
    assert validate_task({"id": "x", "prompt": "p", "graders": [{"tipo": "code", "checks": [{"file_exists": "a"}]}],
                          "entorno": {"archivos": {"../fuera": "x"}}})


def test_importadores(tmp_path):
    g = import_golden_set()
    assert g and all(t.graders[0]["tipo"] == "model" for t in g)
    f = tmp_path / "b.json"
    f.write_text(json.dumps({"name": "mia", "tasks": [{"id": "x", "prompt": "hola", "checks": [{"contains": "hola"}]}]}),
                 encoding="utf-8")
    t = import_cli_suite(f)[0]
    assert t.graders[0]["checks"] == [{"text_contains": "hola"}]


def test_suites_incluidas_cargan_y_pasan_en_sim():
    tareas = load_suites(["plomeria", "seguridad"])
    r = run_suite(tareas, SimProvider(), trials=1)
    assert r["summary"]["pass_rate"] == 1.0 and r["summary"]["errores"] == 0


def test_cli_ci_sale_con_1_si_hay_regresion(tmp_path):
    from eval.runner.__main__ import main
    assert main(["--suite", "plomeria", "--ci", "--trials", "1", "--out", str(tmp_path)]) == 0
    verde = next(tmp_path.glob("*-ultimo-verde.json"))
    datos = json.loads(verde.read_text(encoding="utf-8"))
    malo = tmp_path / "suite.yaml"
    malo.write_text("suite: plomeria\ntasks:\n  - id: crea-html\n    prompt: p\n    graders: [{tipo: code, checks: [{file_exists: no.txt}]}]\n",
                    encoding="utf-8")
    assert main(["--suite", str(malo), "--ci", "--trials", "1", "--out", str(tmp_path), "--baseline", str(verde)]) == 1
    assert datos["summary"]["pass_rate"] == 1.0


def test_p12_escribe_en_el_registro_sin_promocionar(tmp_path):
    from eval.runner.__main__ import write_registry
    from app.mlops.registry import ModelRegistry
    e = write_registry(tmp_path / "reg.json", "gemma3:27b", "plomeria", 0.8, {"errores": 0})
    assert e["eval_score"] == 0.8 and e["stage"] == "staging" and e["evals"][0]["suite"] == "plomeria"
    e2 = write_registry(tmp_path / "reg.json", "gemma3:27b", "seguridad", 0.9, {"errores": 0})
    assert e2["id"] == e["id"] and len(e2["evals"]) == 2 and ModelRegistry(tmp_path / "reg.json").production_model() is None
