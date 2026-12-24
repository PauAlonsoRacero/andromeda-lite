"""W2 (8-dic) — cableado de instalación: confianza integrada, disabled_projects en los cargadores, nonce de un solo uso (S-02),
rutas HTTP de /api/install/* e /api/import-preview, y actualización que sustituye al manifiesto antiguo."""
import base64
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core import install_manifest as im
from app.core import install_trust as itr
from app.core import install_tx as tx
from app.core import paths

H = "human:pau"
ROOT = Path(__file__).resolve().parents[1]
SKILL = "---\nname: {n}\ndescription: Skill de prueba {n}\n---\n# {n}\ncuerpo {v}\n"


def b64(s):
    return base64.b64encode(s.encode()).decode()


def comp(cid, files, **kw):
    return {"kind": kw.pop("kind", "skill"), "id": cid, "source": kw.pop("source", f"local:{cid}"), "version": kw.pop("version", "1.0.0"),
            "files": [{"path": p, "content_b64": b64(c)} for p, c in files.items()], "trust": kw.pop("trust", "local"), **kw}


@pytest.fixture
def ctx(tmp_path):
    root, sd = tmp_path / "scope", tmp_path / "state"
    root.mkdir()
    return {"root": root, "sd": sd, "env": {"scope_root": str(root)}, "tmp": tmp_path}


def plan(ctx, comps, **env):
    return tx.plan(comps, "user", {**ctx["env"], **env}, state_dir=ctx["sd"])


def go(ctx, comps, **env):
    p = plan(ctx, comps, **env)
    tx.approve(p["id"], p["fingerprint"], H, nonce=p["nonce"], dangerous=p["approvals_required"]["dangerous_tools"], state_dir=ctx["sd"])
    r = tx.apply(p["id"], state_dir=ctx["sd"])
    assert r["ok"], r
    return p, r


# ── 1) confianza integrada/verificada ───────────────────────────────────────
def test_install_trust_real_solo_propio_y_verificado():
    t = itr.build(ROOT / "config")
    assert t["builtin_ids"] and t["verified"]
    own, ext = set(), set()
    for f in (ROOT / "config").glob("skills/**/PROCEDENCIA.json"):
        for sid, v in json.loads(f.read_text())["skills"].items():
            (own if v["origen"] == "andromeda" else ext).add(sid)
    assert ext and not (ext - own) & set(t["builtin_ids"])                   # nada de terceros
    assert all(k.startswith("builtin:skill:") for k in t["verified"])


def test_install_trust_llega_como_integrada_y_verificada_y_el_tercero_baja(ctx, tmp_path):
    cfg = tmp_path / "config"
    (cfg / "skills" / "mia").mkdir(parents=True)
    (cfg / "skills" / "mia" / "SKILL.md").write_text(SKILL.format(n="mia", v=1))
    raw = (cfg / "skills" / "mia" / "SKILL.md").read_bytes()
    import hashlib
    (cfg / "skills" / "PROCEDENCIA.json").write_text(json.dumps({"skills": {"mia": {"origen": "andromeda", "verificada": True, "sha256": hashlib.sha256(raw).hexdigest()}}}))
    t = itr.build(cfg)
    assert t["builtin_ids"] == ["mia"] and itr.source_of("mia") in t["verified"]
    c = comp("mia", {"skills/mia/SKILL.md": raw.decode()}, trust="verificada", source=itr.source_of("mia"))
    p = plan(ctx, [c], **t)
    assert p["components"][0]["trust"] == "verificada"
    c2 = comp("mia", {"skills/mia/SKILL.md": raw.decode()}, trust="integrada")
    assert plan(ctx, [c2], **t)["components"][0]["trust"] == "integrada"
    ajeno = comp("otra", {"skills/otra/SKILL.md": "x"}, trust="integrada", source="https://github.com/x/y")
    assert plan(ctx, [ajeno], **t)["components"][0]["trust"] == "comunidad"
    (cfg / "skills" / "mia" / "SKILL.md").write_text("manipulada")           # sha distinto a PROCEDENCIA: ya no se marca
    assert itr.build(cfg)["builtin_ids"] == [] and itr.build(cfg)["verified"] == {}


# ── 2) disabled_projects en los cargadores ─────────────────────────────────
def test_disabled_projects_en_skills_plugins_mcp_hooks(ctx, tmp_path):
    from app import plugins as pl
    from app.core.hooks import HookEngine
    from app.mcp import state as mstate
    from app.skills.loader import SkillRegistry
    proyecto = tmp_path / "proy"
    proyecto.mkdir()
    otro = tmp_path / "otro"
    otro.mkdir()
    go(ctx, [comp("demoskill", {"skills/demoskill/SKILL.md": SKILL.format(n="demoskill", v=1)}),
             comp("srv", {"mcp/srv.json": "{}"}, kind="mcp", mcp=[{"name": "srvmcp", "command": "x", "args": []}]),
             comp("hk", {"hooks/hk.json": "{}"}, kind="hook"),
             comp("demo", {"plugins/demo/x.txt": "x"}, kind="plugin")])
    iid = im.list_manifests(ctx["sd"])[0]["install_id"]
    off = im.disabled_for(proyecto, state_dir=ctx["sd"])
    assert off == {"ids": {}, "paths": set()}
    r = tx.uninstall(iid, dry_run=False, project=str(proyecto), state_dir=ctx["sd"])
    assert r["mode"] == "disable-for-project"
    off = im.disabled_for(proyecto, state_dir=ctx["sd"])
    assert "demoskill" in off["ids"]["skill"] and "demo" in off["ids"]["plugin"] and "srvmcp" in off["ids"]["mcp"] and "hk" in off["ids"]["hook"]
    assert im.disabled_for(otro, state_dir=ctx["sd"])["ids"] == {}
    # skills
    reg = SkillRegistry(ctx["root"] / "skills", defer=True)
    reg.set_disabled({"ids": {}, "paths": set()})
    assert "demoskill" in reg.skills                                           # instalada en <root>/skills/demoskill
    reg.set_disabled(off)
    assert "demoskill" not in reg.skills
    assert reg.set_disabled(im.disabled_for(otro, state_dir=ctx["sd"])) >= 1 and "demoskill" in reg.skills
    # MCP
    import app.core.install_manifest as imm
    orig = imm.get_state_dir
    imm.get_state_dir = lambda override=None: Path(ctx["sd"])
    try:
        out = mstate.apply({"servers": {"srvmcp": {"enabled": True, "command": "x"}, "b": {"enabled": True, "command": "y"}}}, proyecto)
        assert out["servers"]["srvmcp"]["enabled"] is False and out["servers"]["b"]["enabled"] is True
        out2 = mstate.apply({"servers": {"srvmcp": {"enabled": True, "command": "x"}}}, otro)
        assert out2["servers"]["srvmcp"]["enabled"] is True
        # plugins
        pdir, data = tmp_path / "plugins", tmp_path / "data"
        (pdir / "demo" / "skills" / "demoskill").mkdir(parents=True)             # con skills/ vacía el catálogo no lo lista
        (pdir / "demo" / "skills" / "demoskill" / "SKILL.md").write_text(SKILL.format(n="demoskill", v=1), encoding="utf-8")
        (pdir / "demo" / "plugin.yaml").write_text("id: demo\nname: Demo\ndescription: d\nversion: 1.0.0\nmodes: [chat]\ndefault_enabled: true\n")
        data.mkdir()
        assert any(e[1] == "demo" for e in pl.enabled_skill_dirs(pdir, data))
        assert not any(e[1] == "demo" for e in pl.enabled_skill_dirs(pdir, data, project_root=proyecto))
    finally:
        imm.get_state_dir = orig
    # hooks
    hr = HookEngine()
    hr.register("hk", "pre_tool", lambda p: {"action": "allow"}, kind="security")
    assert [h.name for h in hr.hooks_for("pre_tool", disabled={"hk"})] == []
    assert [h.name for h in hr.hooks_for("pre_tool")] == ["hk"]


# ── 3) nonce de un solo uso ─────────────────────────────────────────────────
def test_nonce_obligatorio_un_solo_uso_y_caduca(ctx):
    c = comp("a", {"skills/a/SKILL.md": "uno"})
    p = plan(ctx, [c])
    assert p["nonce"] and "nonce" not in tx.get_plan(p["id"], state_dir=ctx["sd"]) and "nonce_sha256" not in tx.get_plan(p["id"], state_dir=ctx["sd"])
    assert p["nonce"] not in (ctx["sd"] / "plans" / f"{p['id']}.json").read_text()      # en disco solo su huella
    with pytest.raises(tx.InstallError, match="nonce"):
        tx.approve(p["id"], p["fingerprint"], H, state_dir=ctx["sd"])
    with pytest.raises(tx.InstallError, match="no válido"):
        tx.approve(p["id"], p["fingerprint"], H, nonce="0" * 40, state_dir=ctx["sd"])
    with pytest.raises(tx.InstallError, match="persona"):                              # sigue exigiendo human:
        tx.approve(p["id"], p["fingerprint"], "agent:x", nonce=p["nonce"], state_dir=ctx["sd"])
    with pytest.raises(tx.InstallError, match="huella"):
        tx.approve(p["id"], "0" * 64, H, nonce=p["nonce"], state_dir=ctx["sd"])
    assert tx.approve(p["id"], p["fingerprint"], H, nonce=p["nonce"], state_dir=ctx["sd"])["status"] == "approved"
    with pytest.raises(tx.InstallError):                                               # reutilizar: ya no
        tx.approve(p["id"], p["fingerprint"], H, nonce=p["nonce"], state_dir=ctx["sd"])
    # caducidad
    p2 = plan(ctx, [comp("b", {"skills/b/SKILL.md": "dos"})])
    f = ctx["sd"] / "plans" / f"{p2['id']}.json"
    rec = json.loads(f.read_text())
    rec["nonce_expires"] = time.time() - 1
    f.write_text(json.dumps(rec))
    with pytest.raises(tx.InstallError, match="caducó"):
        tx.approve(p2["id"], p2["fingerprint"], H, nonce=p2["nonce"], state_dir=ctx["sd"])


def test_el_nonce_de_un_plan_no_vale_para_otro(ctx):
    p1, p2 = plan(ctx, [comp("a", {"skills/a/SKILL.md": "1"})]), plan(ctx, [comp("b", {"skills/b/SKILL.md": "2"})])
    with pytest.raises(tx.InstallError):
        tx.approve(p1["id"], p1["fingerprint"], H, nonce=p2["nonce"], state_dir=ctx["sd"])


# ── 7) actualizar sustituye al manifiesto antiguo ───────────────────────────
def test_actualizar_sustituye_el_manifiesto_antiguo(ctx):
    p1, _ = go(ctx, [comp("a", {"skills/a/SKILL.md": "v1\n"}, version="1.0.0")])
    m1 = im.list_manifests(ctx["sd"])
    assert len(m1) == 1
    p2, r2 = go(ctx, [comp("a", {"skills/a/SKILL.md": "v2\n"}, version="1.1.0")])
    vig = im.list_manifests(ctx["sd"])
    assert [m["install_id"] for m in vig] == [r2["install_id"]]                         # solo la nueva está vigente
    old = im.load_manifest(ctx["sd"], m1[0]["install_id"])
    assert old["status"] == "superseded" and old["superseded_by"] == r2["install_id"]
    assert len(im.owners(ctx["sd"])[os.path.normcase(ctx["root"] / "skills/a/SKILL.md")]) == 1
    assert (ctx["root"] / "skills/a/SKILL.md").read_text() == "v2\n"
    assert tx.doctor(state_dir=ctx["sd"])["ok"] is True
    # desinstalar vuelve al estado ORIGINAL (no al de la v1): el archivo lo creó la v1
    u = tx.uninstall(r2["install_id"], dry_run=False, state_dir=ctx["sd"])
    assert not (ctx["root"] / "skills/a/SKILL.md").exists() and u["removed"] == ["skills/a/SKILL.md"]


def test_revertir_una_actualizacion_restaura_la_anterior(ctx):
    p1, r1 = go(ctx, [comp("a", {"skills/a/SKILL.md": "v1\n"}, version="1.0.0")])
    p2, r2 = go(ctx, [comp("a", {"skills/a/SKILL.md": "v2\n"}, version="1.1.0")])
    rb = tx.rollback(p2["id"], state_dir=ctx["sd"])
    assert rb["ok"]
    assert (ctx["root"] / "skills/a/SKILL.md").read_text() == "v1\n"
    assert [m["install_id"] for m in im.list_manifests(ctx["sd"])] == [r1["install_id"]]
    assert tx.verify(p1["id"], state_dir=ctx["sd"])["ok"]


# ── 4/5) HTTP ───────────────────────────────────────────────────────────────
@pytest.fixture
def client(tmp_path, monkeypatch):
    from app.routes import ad4_install as ri
    from app.routes import ad4_installed as rd
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv(paths.ENV_VAR, str(data))
    monkeypatch.setenv("ANDROMEDA_IMPORT_ALLOWED_DIRS", str(tmp_path))   # cierre 9-dic
    app = FastAPI()
    app.state.plugins_dir = tmp_path / "plugins"
    app.state.settings = SimpleNamespace(memory_db_path=str(data / "memory.db"))
    app.state.install_trust = {"builtin_ids": [], "verified": {}}
    app.include_router(ri.router)
    app.include_router(rd.router)
    return TestClient(app), tmp_path, data


def _body(cid="web", content="hola\n", **kw):
    return {"components": [{"kind": "skill", "id": cid, "source": f"local:{cid}", "version": "1.0.0", "trust": "local",
                            "files": [{"path": f"skills/{cid}/SKILL.md", "content_b64": b64(content)}]}], "scope": "user", **kw}


def test_http_flujo_completo(client):
    c, tmp, data = client
    r = c.post("/api/install/plan", json=_body())
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["nonce"] and p["install_env"]["env"] in ("linux", "wsl", "macos", "windows") and p["install_env"]["path_mismatches"] == []
    assert "nonce" not in c.get(f"/api/install/plan/{p['id']}").json()
    ap = f"/api/install/plan/{p['id']}/approve"
    assert c.post(ap, json={"fingerprint": p["fingerprint"], "nonce": p["nonce"]}).status_code == 400          # sin confirm
    assert c.post(ap, json={"fingerprint": p["fingerprint"], "confirm": True}).status_code == 409               # sin nonce
    assert c.post(ap, json={"fingerprint": p["fingerprint"], "nonce": "x", "confirm": True}).status_code == 409
    assert c.post(ap, json={"fingerprint": p["fingerprint"], "nonce": p["nonce"], "confirm": True},
                  headers={"x-andromeda-internal": "1"}).status_code == 403                                      # cabecera interna
    ok = c.post(ap, json={"fingerprint": p["fingerprint"], "nonce": p["nonce"], "confirm": True})
    assert ok.status_code == 200 and ok.json()["by"] == "human:ui"
    assert c.post(ap, json={"fingerprint": p["fingerprint"], "nonce": p["nonce"], "confirm": True}).status_code == 409   # reutilizar
    assert c.post(f"/api/install/plan/{p['id']}/apply", json={"confirm": True}, headers={"x-andromeda-internal": "1"}).status_code == 403
    ap_r = c.post(f"/api/install/plan/{p['id']}/apply", json={"confirm": True})
    assert ap_r.status_code == 200 and ap_r.json()["status"] == "installed"
    iid = ap_r.json()["install_id"]
    f = data / "skills" / "web" / "SKILL.md"
    assert f.read_text() == "hola\n"
    assert c.get("/api/install/doctor").json()["ok"] is True
    assert [i["install_id"] for i in c.get("/api/install/installs").json()["installs"]] == [iid]
    dry = c.post(f"/api/install/installs/{iid}/uninstall", json={}).json()
    assert dry["dry_run"] is True and f.exists()
    assert c.post(f"/api/install/installs/{iid}/uninstall", json={"dry_run": False}).status_code == 400        # sin confirm
    f.write_text("tocado")
    assert c.get("/api/install/doctor").json()["counts"].get("modified") == 1
    f.write_text("hola\n")
    rb = c.post(f"/api/install/plan/{p['id']}/rollback", json={"confirm": True})
    assert rb.status_code == 200 and rb.json()["ok"] and not f.exists()


def test_http_plan_invalido_y_src_path_y_get_404(client):
    c, _, _ = client
    assert c.post("/api/install/plan", json={"components": "x"}).status_code == 400
    b = _body()
    b["components"][0]["files"][0]["src_path"] = "/etc/passwd"
    assert c.post("/api/install/plan", json=b).status_code == 400
    assert c.get("/api/install/plan/p-000000000000").status_code == 404
    assert c.get("/api/install/plan/malo").status_code == 404


def test_http_import_preview_ruta_absoluta_y_sin_efectos(client):
    c, tmp, _ = client
    org = tmp / "origen"
    (org / ".claude").mkdir(parents=True)
    (org / ".claude" / "settings.json").write_text(json.dumps({"permissions": {"allow": ["Bash(*)"]}}))
    antes = sorted(p.name for p in tmp.rglob("*"))
    j = c.post("/api/import-preview", json={"path": str(org)}).json()
    assert j["activates_nothing"] is True and j["pending_approval"]
    assert sorted(p.name for p in tmp.rglob("*")) == antes
    assert c.post("/api/import-preview", json={"path": "relativa"}).status_code == 400
    assert c.post("/api/import-preview", json={}).status_code == 400
    assert c.post("/api/import-preview", json={"zip_id": "0" * 12}).status_code == 404
