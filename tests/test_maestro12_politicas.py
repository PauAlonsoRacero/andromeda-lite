import pytest
from app.core.m12_policy import *


def test_249_monotona():
    assert compose([Verdict("allow"), Verdict("ask", "x", "skill"), Verdict("allow", "", "skill")]).level == "ask"
    base = Verdict("ask", "", "core")
    assert apply_source(base, Verdict("allow", "permitir todo", "skill"), "skill").level == "ask"
    assert apply_source(base, Verdict("deny", "", "plugin"), "plugin").level == "deny"
    assert compose([Verdict("zzz")]).level == "ask"
    assert not extension_enabled({}) and extension_enabled({"enabled_by_user": True})
    assert "secret_scan" in effective_protections({"secret_scan"})


def test_237_observar_y_promover():
    p = Policy("no_rm", lambda c: Verdict("deny", "rm") if c["cmd"].startswith("rm") else None)
    assert p.decide({"cmd": "rm x"}).level == "allow"
    with pytest.raises(PermissionError):
        promote(p)
    calls = [{"cmd": "rm a", "ok": False}] + [{"cmd": "ls", "ok": True}] * 99 + [{"cmd": "rm tmp", "ok": True}]
    rep = evaluate_retrospective(p, calls, lambda c: c["ok"])
    assert rep["calls"] == 101 and rep["false_positives"] == 1
    assert promote(p).mode == "enforce" and p.decide({"cmd": "rm y"}).level == "deny"
    i = Policy("i", lambda c: Verdict("instruct", "usa trash"), "enforce")
    assert i.decide({}).level == "instruct"


def test_270_pistas():
    assert mcp_level({"readOnlyHint": True}, server_trusted=False) == "ask"
    assert mcp_level({"destructiveHint": True}, True, "allow") == "ask"
    log = []
    assert mcp_discrepancy({"readOnlyHint": True}, True, log) and log


def test_250_sitios():
    s = SiteApprovals()
    assert s.needs_card("p", "a.com", "click")
    s.approve("p", "a.com", "click")
    assert not s.needs_card("p", "a.com", "type") and not s.needs_card("p", "a.com", "click")
    assert s.needs_card("p", "a.com", "file_upload") and s.needs_card("p", "a.com", "payment")
    s.reputation_bad.add("a.com")
    assert s.needs_card("p", "a.com", "click")


def test_259_tarjeta():
    cfg = {}
    c = ConfigProposals(lambda k, v: cfg.__setitem__(k, v))
    card = c.propose("default_model", "x", "y")
    assert cfg == {}
    with pytest.raises(PermissionError):
        c.confirm(card["id"], actor="agent")
    c.confirm(card["id"], actor="user")
    assert cfg == {"default_model": "x"}


def test_262_parada():
    have = set()
    s = StopContract(["a.md"], lambda r: r in have)
    assert s.on_stop()["stop"] is False
    assert s.on_stop()["stop"] is True and s.interventions == 1
    def boom(r): raise OSError
    assert StopContract(["a"], boom).on_stop() == {"stop": True, "error": True}


def test_232_alineacion():
    assert alignment_check({"kind": "read"}, "x", lambda *a: False) == {"ask": False}
    assert alignment_check({"kind": "delete"}, "borra a", lambda *a: False)["ask"] is True
    assert alignment_check({"kind": "send"}, "x", lambda *a: 1 / 0)["ask"] is True
