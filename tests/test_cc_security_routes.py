"""C1 · /api/cc/{hooks,safe-mode,config-precedence,permission-notes}: solo lectura, con cliente real y datos temporales."""
import json

from tests.test_agent_loop import _client


def test_rutas_de_solo_lectura(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as c:
        h = c.get("/api/cc/hooks").json()
        assert h["read_only"] and any(m["claude_code"] == "PreCompact" for m in h["events"]) and h["internal"]
        s = c.get("/api/cc/safe-mode").json()
        assert s["active"] is False and s["banner"] is None
        p = c.get("/api/cc/config-precedence").json()
        assert p["read_only"] and any(r["key"] == "hooks.json" for r in p["matrix"])
        n = c.get("/api/cc/permission-notes").json()
        assert "NO es una frontera" in n["command_rule_limit"]
        for ruta in ("/api/cc/hooks", "/api/cc/safe-mode", "/api/cc/config-precedence"):
            assert c.put(ruta, json={}).status_code in (404, 405) and c.post(ruta, json={}).status_code in (404, 405)


def test_modo_seguro_visible_en_la_ruta(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_SAFE_MODE", "restricted")
    with _client(tmp_path, monkeypatch) as c:
        s = c.get("/api/cc/safe-mode").json()
    assert s["active"] and "hooks" in s["banner"]["disabled"] and "instructions" in s["banner"]["disabled"]
