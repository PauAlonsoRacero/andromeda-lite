"""AD4 IN-07: coste en contexto y uso de lo instalado; desactivar reduce el prompt inicial en lo mostrado."""
import json
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app import plugins as pl  # noqa: E402
from app.core import installed_cost as ic  # noqa: E402


def _plugin(root: Path, pid: str, skills: dict[str, str]) -> None:
    d = root / pid
    (d / ".claude-plugin").mkdir(parents=True)
    (d / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": pid, "description": "x", "version": "1.0.0"}), encoding="utf-8")
    for n, desc in skills.items():
        (d / "skills" / n).mkdir(parents=True)
        (d / "skills" / n / "SKILL.md").write_text(f"---\nname: {n}\ndescription: {desc}\n---\n# {n}\n" + ("cuerpo " * 200) + "\n", encoding="utf-8")


@pytest.fixture()
def env(tmp_path):
    data, pdir = tmp_path / "data", tmp_path / "plugins_vacio"
    pdir.mkdir()
    user = data / "plugins"
    _plugin(user, "grande", {"uno-skill": "Hace una cosa larga " + "detalle " * 30, "dos-skill": "Otra cosa distinta " + "mas " * 20})
    _plugin(user, "chico", {"solo-skill": "Breve."})
    pl.save_state(data, {"grande": {"enabled": True, "modes": ["chat", "code"]}, "chico": {"enabled": True, "modes": ["chat", "code"]}})
    return pdir, data


def test_tokens_por_extension_y_orden(env):
    pdir, data = env
    r = ic.measure(pdir, data)
    by = {p["id"]: p for p in r["plugins"]}
    assert by["grande"]["tokens_always"] > by["chico"]["tokens_always"] > 0
    assert by["grande"]["tokens_on_demand"] > 400 and by["grande"]["heaviest"] in ("grande:uno-skill", "uno-skill")
    assert r["plugins"][0]["id"] == "grande" and r["total_always_tokens"] == sum(p["tokens_always"] for p in r["plugins"])
    assert by["grande"]["last_used"] is None and by["grande"]["usage_known"] is False and by["grande"]["unused"] is None
    assert by["grande"]["tokens_mcp"] is None and r["basis"]


def test_ultimo_uso_y_sin_uso_solo_con_datos(env):
    pdir, data = env
    now = time.time()
    usage = {"uno-skill": {"activations": 3, "last_used": now - 86400 * 2}}
    by = {p["id"]: p for p in ic.measure(pdir, data, usage=usage, now=now)["plugins"]}
    assert by["grande"]["days_since_use"] == 2.0 and by["grande"]["unused"] is False and by["grande"]["activations"] == 3
    assert by["chico"]["unused"] is True and by["chico"]["last_used"] is None


def test_desactivar_reduce_el_prompt_en_lo_mostrado(env):
    pdir, data = env
    antes = ic.prompt_index_tokens(pdir, data)
    shown = {p["id"]: p["tokens_always"] for p in ic.measure(pdir, data)["plugins"]}
    v = ic.verify_reduction(pdir, data, "grande")
    assert v["matches"] and v["reduction"] == shown["grande"] > 0 and v["prompt_with"] == antes
    pl.save_state(data, {**pl.load_state(data), "grande": {"enabled": False, "modes": ["chat", "code"]}})
    despues = ic.prompt_index_tokens(pdir, data)
    assert antes - despues == shown["grande"]
    r = {p["id"]: p for p in ic.measure(pdir, data)["plugins"]}
    assert r["grande"]["tokens_always"] == 0 and r["grande"]["tokens_if_enabled"] == shown["grande"]
    assert r["grande"]["actions"]["enable"] and r["grande"]["actions"]["disable"] is None


def test_acciones_y_plan_con_install_tx_falso(env):
    pdir, data = env
    row = next(p for p in ic.measure(pdir, data)["plugins"] if p["id"] == "chico")
    assert row["actions"]["disable"]["body"] == {"enabled": False} and row["removable"] and row["actions"]["uninstall_plan"]

    class Tx:
        @staticmethod
        def uninstall(install_id, dry_run=True, keep_data=False, project=None):
            assert dry_run is True
            return {"removes": [install_id], "keep_data": keep_data}
    assert ic.uninstall_plan("abc", tx=Tx) == {"available": True, "plan": {"removes": ["abc"], "keep_data": False}}


def test_mcp_tokens_solo_si_se_conocen(env):
    pdir, data = env
    tools = [{"server": "playwright", "name": "nav", "description": "d" * 80, "schema": {"a": 1}}]
    assert ic._mcp_tokens(["playwright"], tools) > 0 and ic._mcp_tokens(["otro"], tools) == 0 and ic._mcp_tokens(["x"], None) is None


def test_topes_reales_del_prompt_se_informan_aparte(env):
    pdir, data = env
    v = ic.verify_reduction(pdir, data, "grande")
    rp = v["real_prompt"]
    assert rp["max_skills"] == 8 and 0 < rp["reduction"] <= v["reduction"] and rp["with"] <= rp["max_tokens"] + 8


def test_rutas_solo_lectura(env, tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_IMPORT_ALLOWED_DIRS", str(tmp_path))   # cierre 9-dic
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from types import SimpleNamespace
    from app.routes import ad4_installed as r
    pdir, data = env
    app = FastAPI()
    app.state.plugins_dir = pdir
    app.state.settings = SimpleNamespace(memory_db_path=str(data / "memory.db"))
    app.include_router(r.router)
    c = TestClient(app)
    j = c.get("/api/installed").json()
    assert {p["id"] for p in j["plugins"]} == {"grande", "chico"} and j["usage_known"] is True
    assert c.get("/api/installed/grande/verify").json()["matches"] is True
    up = c.get("/api/installed/chico/uninstall-plan").json()
    assert "available" in up
    assert c.get("/api/installed/..%2Fx/verify").status_code in (400, 404)
    org = tmp_path / "origen"
    (org / ".claude").mkdir(parents=True)
    (org / ".claude" / "settings.json").write_text(json.dumps({"permissions": {"allow": ["Bash(*)"]}}), encoding="utf-8")
    pv = c.post("/api/import-preview", json={"path": str(org)}).json()
    assert pv["pending_approval"][0]["literal"] == "allow: Bash(*)" and pv["activates_nothing"] is True
    assert c.post("/api/import-preview", json={"path": "relativa"}).status_code == 400
