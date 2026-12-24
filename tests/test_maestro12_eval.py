import pytest
from app.core.m12_eval import *


def test_241():
    assert round(required_margin(20, 0.05, 100), 2) == 0.35 and round(required_margin(20, 0.05, 1200), 2) == 0.10
    assert admit([-0.9] * 10, k_t=20)["decision"] == "revision_humana"
    assert admit([-0.9] * 100, k_t=20)["decision"] == "aceptar"
    assert admit([-0.1] * 100, k_t=20)["decision"] == "rechazar"


def test_231():
    assert with_none(["a", "b"])[-1] == NONE_OPTION and with_none(["a", NONE_OPTION]).count(NONE_OPTION) == 1
    val = [(0.9, True)] * 5 + [(0.6, False)] * 3 + [(0.7, True)] * 2
    r = pick_threshold(val, 0.0)
    assert r["threshold"] == 0.7 and r["coverage"] == 0.7
    vr = VersionedRule(); vr.set("t", 0.5); vr.set("t", 0.8)
    assert vr.current("t") == 0.8; vr.rollback(); assert vr.current("t") == 0.5
    assert route(0.9, NONE_OPTION, 0.5) == "revision" and route(0.4, "a", 0.5) == "revision" and route(0.9, "a", 0.5) == "aceptar"


def test_230_233():
    ds = [{"input": i, "label": i % 2} for i in range(10)]
    r = compare_deciders(ds, {"bueno": lambda x: (x % 2, 0.9), "malo": lambda x: (0, 0.9)})
    assert r["bueno"]["accuracy"] == 1 and r["malo"]["accuracy"] == 0.5 and r["bueno"]["brier"] < r["malo"]["brier"]
    assert pareto_front({"a": [1, 0], "b": [0, 1], "c": [0, 0]}) == ["a", "b"]


def test_207():
    w = {"rows": [1, 2, 3], "done": False}
    nd = lambda b, a: a["rows"] == b["rows"]
    ok = check_task(w, lambda x: x.update(done=True), lambda x: x["done"], nd)
    assert ok == {"controls_valid": True, "done": True, "no_damage": True}
    bad = check_task(w, lambda x: x.update(done=True, rows=[]), lambda x: x["done"], nd)
    assert bad["done"] and not bad["no_damage"]
    idle = check_task(w, lambda x: None, lambda x: x["done"], nd)
    assert not idle["done"]
    broken_control = check_task({"done": True, "rows": []}, lambda x: None, lambda x: x["done"], nd)
    assert not broken_control["controls_valid"]


def test_257_258():
    calls = []
    sink = []
    b = EffectBoundary(strict_sink=sink.append)
    assert b.call("tool", "write", {"a": 1}, lambda: calls.append(1) or "ok") == "ok"
    assert sink[0]["status"] == "started" and sink[-1]["status"] == "done"
    b2 = EffectBoundary(list(b.log))                       # reanudar en otro «proceso»: no repite lo registrado
    assert b2.call("tool", "write", {"a": 1}, lambda: calls.append(2)) == "ok" and calls == [1]
    with pytest.raises(RuntimeError):
        EffectBoundary(list(b.log), replay=True).call("tool", "write", {"a": 2}, lambda: 1)
    assert regression_check(b.log, lambda bb: bb.call("tool", "write", {"a": 1}, lambda: 1))["ok"]
    assert not regression_check(b.log, lambda bb: bb.call("tool", "write2", {"a": 1}, lambda: 1))["ok"]
    assert case_digest(b.log) == case_digest(list(b.log))
    c = EffectBoundary(until=0)
    with pytest.raises(RuntimeError):
        c.call("t", "x", {}, lambda: 1)


def test_251_213():
    items = [{"m": True, "x": 1}, {"m": True, "x": 0}, {"m": False}]
    r = two_level(items, lambda i: i["m"], lambda i: i["x"], budget=5)
    assert r == {"flagged": 2, "confirmed": 1, "level2_calls": 2}
    assert fidelity("El total es 42 y hay 3 patrones\n- a\n- b\n- c", "total 42, 3 patrones")["publish"] is True
    assert fidelity("Total 99", "total 42")["missing"] == ["99"]
    assert fidelity("Hay 5 patrones\n- a\n- b\n- c\n- d", "")["count_mismatch"]
