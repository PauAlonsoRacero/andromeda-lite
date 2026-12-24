import itertools

import pytest

from app.metrics.golden import GoldenStore, evaluate, pass_k, run_suite

C = {"id": "c1", "prompt": "x", "checks": [{"type": "contains", "text": "hola"}, {"type": "max_chars", "n": 20}]}


def test_evaluate_checks():
    assert evaluate(C, "Hola mundo")[0]
    ok, fails = evaluate(C, "adiós " * 10)
    assert not ok and len(fails) == 2


def test_unknown_check_fails_not_passes():
    assert not evaluate({"checks": [{"type": "magia"}]}, "x")[0]


def test_pass_k_requires_all_runs():
    outs = itertools.cycle(["hola", "hola", "adiós"])
    r = pass_k(C, lambda c: next(outs), 3)
    assert r["passed"] is False and r["pass_rate"] == pytest.approx(2 / 3)


def test_pass_k_all_good():
    assert pass_k(C, lambda c: "hola", 3)["passed"]


def test_runner_exception_is_a_failure():
    def boom(c):
        raise TimeoutError
    r = pass_k(C, boom, 3)
    assert not r["passed"] and "TimeoutError" in r["runs"][0]["fails"][0]


def test_suite_flags_regressions_against_baseline():
    cases = [C, {"id": "c2", "prompt": "y", "checks": [{"type": "json_valid"}]}]
    out = run_suite(cases, lambda c: "hola" if c["id"] == "c1" else "no es json", 3, baseline={"c1": True, "c2": False})
    assert out["passed"] == 1 and out["regressions"] == [] and out["ok"]
    bad = run_suite(cases, lambda c: "adiós", 3, baseline={"c1": True})
    assert bad["regressions"] == ["c1"] and not bad["ok"]


def test_candidate_requires_opt_in_and_promotion_requires_checks(tmp_path):
    st = GoldenStore(tmp_path / "g.db")
    with pytest.raises(PermissionError):
        st.add_candidate("k1", prompt="p")
    st.add_candidate("k1", prompt="p", note="salió mal", opt_in=True)
    assert st.list("candidate")[0]["id"] == "k1" and not st.list("golden")
    with pytest.raises(ValueError):
        st.promote("k1", [])
    st.promote("k1", [{"type": "contains", "text": "ok"}])
    assert st.list("golden")[0]["checks"] and not st.list("candidate")


def test_candidate_stays_local_no_network(tmp_path, monkeypatch):
    import socket
    monkeypatch.setattr(socket.socket, "connect", lambda *a, **k: (_ for _ in ()).throw(AssertionError("red")))
    GoldenStore(tmp_path / "g.db").add_candidate("k", prompt="p", opt_in=True)
