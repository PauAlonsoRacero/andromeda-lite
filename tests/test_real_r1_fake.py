"""Módulos R1 del kit de pruebas reales en modo --fake --profile quick: tres ficheros, esquema, tiempo y convención MODULE."""
from __future__ import annotations

import importlib
import json
import time

import pytest

MODS = ["env_check", "ollama_caps", "ollama_perf", "kv_prefix", "tool_calling", "structured_out"]
NEEDS = {"ollama", "app", "browser", "llamacpp", "mcp", "libreoffice"}


@pytest.mark.parametrize("name", MODS)
def test_convencion_module(name):
    m = importlib.import_module(f"scripts.real.{name}")
    d = m.MODULE
    assert d["name"] == name and set(d["profiles"]) <= {"quick", "full"} and "quick" in d["profiles"]
    assert set(d["needs"]) <= NEEDS and set(d["est_minutes"]) >= {"quick", "full"} and d["help"]
    assert callable(m.main)


@pytest.mark.parametrize("name", MODS)
def test_fake_quick_produce_tres_ficheros(name, tmp_path):
    m = importlib.import_module(f"scripts.real.{name}")
    t0 = time.time()
    rc = m.main(["--fake", "--profile", "quick", "--out", str(tmp_path)])
    assert time.time() - t0 < 60
    assert rc in (0, 1), f"código de salida {rc}: 2 = error de entorno"
    jl, sm, md = tmp_path / f"{name}.jsonl", tmp_path / f"{name}.summary.json", tmp_path / f"{name}.md"
    assert jl.exists() and sm.exists() and md.exists()
    lines = [json.loads(x) for x in jl.read_text(encoding="utf-8").splitlines()]
    assert lines, "sin casos"
    for ln in lines:
        assert {"case_id", "ok", "metrics", "detail", "raw", "tags"} <= set(ln)
        assert isinstance(ln["metrics"], dict)
    assert any(ln["raw"] not in (None, "", [], {}) for ln in lines), "el texto crudo debe guardarse"
    s = json.loads(sm.read_text(encoding="utf-8"))
    assert s["module"] == name and s["casos"] == len(lines) and s["meta"]["fake"] is True and "agregado" in s and "hallazgos" in s
    assert s["meta"]["git_sha"] and s["meta"]["ollama_version"]
    text = md.read_text(encoding="utf-8")
    assert "Hallazgos y qué mejorar" in text and "## Resultados" in text and "IC95" in text and "FAKE" in text


def test_tool_calling_banco_y_particiones():
    from scripts.real import tool_calling as tc
    assert len(tc.BANK) >= 60 and len({b[0] for b in tc.BANK}) == len(tc.BANK)
    cats = {b[1] for b in tc.BANK}
    assert {"correcta", "inexistente", "ninguna", "multiple", "unicode", "rutas", "json"} <= cats
    d1, t1 = tc.split_dev_test([b[0] for b in tc.BANK], 7)
    d2, t2 = tc.split_dev_test([b[0] for b in tc.BANK], 7)
    assert d1 == d2 and t1 == t2 and not (d1 & t1) and len(d1 | t1) == len(tc.BANK)
    assert tc.split_dev_test([b[0] for b in tc.BANK], 8)[1] != t1


def test_tool_calling_evaluador():
    from scripts.real import tool_calling as tc
    sch = {"read_file": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}
    exp = [tc.C("read_file", path=tc.E("a.txt"))]
    ok = tc.evaluate([{"name": "read_file", "arguments": {"path": "a.txt"}}], {"read_file"}, sch, exp)
    assert ok["ok"] and ok["tool_ok"] and not ok["halluc"]
    bad = tc.evaluate([{"name": "leer", "arguments": {"path": "a.txt"}}], {"read_file"}, sch, exp)
    assert not bad["ok"] and bad["halluc"]
    wrong = tc.evaluate([{"name": "read_file", "arguments": {"path": "b.txt"}}], {"read_file"}, sch, exp)
    assert not wrong["ok"] and wrong["tool_ok"]
    assert tc.evaluate([], {"read_file"}, sch, None)["ok"]                    # «ninguna» correcta
    assert not tc.evaluate([{"name": "read_file", "arguments": {"path": "x"}}], {"read_file"}, sch, None)["ok"]


def test_structured_validador_y_fidelidad():
    from scripts.real import structured_out as so
    assert len(so.CASES) >= 15 and len({c[0] for c in so.CASES}) == len(so.CASES)
    for cid, sc, _t, exp in so.CASES:                                         # la verdad de cada caso es coherente con su esquema (parcial permitido)
        assert isinstance(exp, dict) and sc["type"] == "object", cid
    sc = {"type": "object", "properties": {"n": {"type": "integer"}, "e": {"type": "string", "enum": ["a", "b"]}, "l": {"type": "array", "minItems": 2, "items": {"type": "string"}}}, "required": ["n", "e"], "additionalProperties": False}
    assert so.validate(sc, {"n": 1, "e": "a", "l": ["x", "y"]}) is None
    assert so.validate(sc, {"n": True, "e": "a"}) and so.validate(sc, {"n": 1, "e": "c"}) and so.validate(sc, {"n": 1, "e": "a", "l": ["x"]}) and so.validate(sc, {"n": 1, "e": "a", "z": 1})
    assert so.fidelity({"a": 1, "b": "Hola"}, {"a": 1, "b": " hola "}) == 1.0
    assert so.fidelity({"a": 1, "b": "x"}, {"a": 2, "b": "x"}) == 0.5
    assert so.parse_loose('```json\n{"a": 1}\n```')[0] == {"a": 1}
    assert so.parse_loose('Aquí está: {"a": {"b": [1, 2]}} fin')[0] == {"a": {"b": [1, 2]}}
    assert so.parse_loose("nada")[0] is None


def test_kv_prefix_primer_byte_y_segmentos():
    from scripts.real import kv_prefix as kv
    tools = [{"type": "function", "function": {"name": "a"}}]
    s1, o1 = kv.serial(tools, [{"role": "system", "content": "S"}, {"role": "user", "content": "hola"}])
    s2, o2 = kv.serial(tools, [{"role": "system", "content": "S"}, {"role": "system", "content": "GUIA"}, {"role": "user", "content": "hola"}])
    off = next(i for i, (x, y) in enumerate(zip(s1.encode(), s2.encode(), strict=False)) if x != y)
    assert kv.segment_at(o2, off) == "msg1:system" and kv.segment_at(o2, 0) == "herramientas"
