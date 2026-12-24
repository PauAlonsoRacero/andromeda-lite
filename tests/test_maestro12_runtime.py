import pytest
from app.core.m12_runtime import *


def test_199():
    cancelled = []
    q = SlotQueue(cancelled.append)
    assert q.submit({"id": "bg", "prio": "background"}) == "running"
    assert q.submit({"id": "ui", "prio": "interactive"}) == "running" and cancelled == ["bg"]
    q.done()
    assert q.running["id"] == "bg" and q.trace.count(("start", "bg")) == 2
    q2 = SlotQueue(lambda i: None); q2.submit({"id": "a", "prio": "background", "on_evict": "drop"}); q2.submit({"id": "b", "prio": "interactive"}); q2.done()
    assert q2.running is None


def test_200():
    arr = [{"i": i} for i in range(5000)]
    for i in (100, 2000, 4000):
        arr[i] = {"i": i, "error": "boom"}
    r = compress_json_array(arr)
    assert sum(1 for x in r["compressed"] if x.get("error")) == 3 and r["original"] is arr and r["pointer"]
    assert compress_json_array([1, 2, 3])["pointer"] is None
    assert compress_new_only("PREF", "abcdefgh", lambda t: t[:3]).startswith("PREF")


def test_201():
    g = {brevity_group(f"c{i}") for i in range(200)}
    assert g == {"control", "nota"}
    assert brevity_report([{"group": "nota", "tokens": 5}])["label"] == "estimado"
    r = brevity_report([{"group": "control", "tokens": 100}, {"group": "nota", "tokens": 70}])
    assert r["label"] == "medido" and round(r["saving"], 2) == 0.3
    b = BrevityLevel("bajo"); assert b.get(True, "alto") == "bajo" and b.get(False, "alto") == "alto"


def test_208():
    s = SteerQueue(); s.add("hazlo en francés")
    s.writing = True; assert s.at_safe_boundary() == []
    s.writing = False; m = s.at_safe_boundary()
    assert m[0]["content"] == "hazlo en francés" and s.history and s.at_safe_boundary() == []


def test_216():
    a = AuxModels(100, {"a": 40, "b": 40, "c": 40})
    a.use("a"); a.use("b"); a.use("a"); a.use("c")
    assert list(a.loaded) == ["a", "c"] and a.peak <= 100
    a.inflight["a"] = 1; a.inflight["c"] = 1
    with pytest.raises(MemoryError):
        a.use("b")


def test_238():
    ses = []
    r = agent_report("bucle", "falló con sk-ABCDEFGHIJKLMNOPQRST y password=hunter2", ses)
    assert "sk-" not in r["detail"] and "hunter2" not in r["detail"] and ses
    assert policy_allows("report", "deny") and not policy_allows("x", "deny")


def test_252_253():
    hw = {"vram_gb": 8, "mem_bw_gbs": 400}
    e = estimate_fit(7, 4, 8192, layers=32, kv_heads=8, head_dim=128, hw=hw)
    assert e["fits"] and e["tok_s_est"] > 0 and "verify" in e
    big = estimate_fit(70, 4, 32768, layers=80, kv_heads=8, head_dim=128, hw=hw)
    assert not big["fits"]
    m = Measured(); m.record("x", 30.0, 400)
    assert m.best("x", e)["source"] == "medido" and m.best("y", e)["source"] == "estimado"
    p = Profiles(); p.define("m", "rapido", temperature=0.2); p.define("m", "largo", temperature=0.2, num_ctx=32768)
    assert p.resolve("m:rapido") == ("m", {"temperature": 0.2}) and p.resolve("m")[0] == "m"
    assert p.needs_reload("m:rapido", "m:largo") and not p.needs_reload("m:rapido", "m")


def test_260():
    t0 = [0.0]
    t = Triggers("tok", ["*.md"], 1.0, clock=lambda: t0[0])
    assert t.file_changed("a.md") and not t.file_changed("a.md") and not t.file_changed("a.exe")
    assert not t.webhook(None, {}) and not t.webhook("Bearer mal", {}) and t.webhook("Bearer tok", {"x": 1})
    assert all(j["payload_trusted"] is False for j in t.jobs)


def test_266():
    assert "SIN EVIDENCIA" in evidence_block([])
    assert "pytest" in evidence_block([{"level": "E2", "cmd": "pytest", "result": "3 passed", "not_checked": "Windows"}])


def test_267():
    p = sandbox_profile("/w", home="/h", local_denies=["/w/secreto"])
    assert sandbox_allows(p, "stat", "/h") and not sandbox_allows(p, "list", "/h") and not sandbox_allows(p, "read", "/h/secreto")
    assert sandbox_allows(p, "write", "/w/a.txt") and not sandbox_allows(p, "read", "/w/.env") and not sandbox_allows(p, "read", "/w/secreto")
    with pytest.raises(RuntimeError):
        sandbox_profile("/w", home="/h", available=False)


def test_269():
    g = Guardian(lambda t, a: "ask" if t == "write" else "allow", lambda t, a: False, lambda t: {"token": "T"})
    seen = {}
    assert g.call("read", {"x": 1}, lambda a: seen.update(a) or "ok") == "ok" and seen["token"] == "T"
    with pytest.raises(PermissionError):
        g.call("write", {}, lambda a: 1)
    ct = CustomTool("t", lambda gd, **kw: gd.call("read", kw, lambda a: "r"), {"id"}, "pau")
    assert ct.run(g, id=1) == "r"
    with pytest.raises(PermissionError):
        ct.run(g, id=1, other=2)
    with pytest.raises(PermissionError):
        ct.publish("otro")
    ct.publish("pau"); assert ct.shared


class _S:
    def list_tools(self): return [{"name": "b", "inputSchema": {"required": ["x"]}}, {"name": "a"}]
    def call(self, n, p): return {"n": n}


def test_272():
    import json
    assert json.loads(mcp_cli("list", _S()))["tools"] == ["a", "b"]
    assert json.loads(mcp_cli("call", _S(), {"name": "b", "params": {}}))["ok"] is False
    assert json.loads(mcp_cli("call", _S(), {"name": "b", "params": {"x": 1}}))["ok"]
    assert json.loads(mcp_cli("tunnel", _S()))["ok"] is False and json.loads(mcp_cli("tunnel", _S(), tunnel_consent=True))["ok"]


def test_210():
    out = []
    cf = CredentialFill({"a.com": {"pau": "SECRETO"}})
    assert cf.accounts_for("a.com") == 1 and cf.accounts_for("evil-a.com") == 0
    assert not cf.fill("evil-a.com", "pau", lambda *a: True, out.append)["filled"]
    assert not cf.fill("a.com", "pau", lambda *a: False, out.append)["filled"] and out == []
    r = cf.fill("a.com", "pau", lambda *a: True, out.append, once=True)
    assert r == {"filled": True} and out == ["SECRETO"] and not cf.fill("a.com", "pau", lambda *a: True, out.append, once=True)["filled"]


def test_268():
    c = CasStore()
    base = c.commit({"a": "1", "b": "1"})
    x = c.commit({"a": "2", "b": "1"}, base); y = c.commit({"a": "1", "b": "3"}, base)
    assert c.merge(base, x, y) == {"a": "2", "b": "3"}
    z = c.commit({"a": "9", "b": "1"}, base)
    with pytest.raises(ValueError):
        c.merge(base, x, z)
    assert c.merge(base, x, z, {"a"})["a"] == "9" and c.checkout(base) == {"a": "1", "b": "1"}
