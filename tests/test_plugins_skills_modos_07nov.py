"""Plugins (paquetes de skills + conectores), skills por modo (Andromeda Chat / Code) y conectores CLI. 07/11/2026."""
import json
from pathlib import Path

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import plugins as pl
from app.skills import spec
from app.skills.loader import CURRENT_MODE, SkillRegistry, set_mode, skill_modes

ROOT = Path(__file__).resolve().parents[1]
PLUG = ROOT / "config" / "plugins"


def _andromeda():
    """Los plugins propios (plugin.yaml). Los de Claude se prueban en test_claude_catalog_07nov.py."""
    return [p for p in pl.catalog(PLUG) if p["format"] == "andromeda"]


def test_catalogo_de_plugins_bien_formado():
    cat = _andromeda()
    assert len(cat) >= 10
    servidores = set(yaml.safe_load((ROOT / "config/mcp_servers.yaml").read_text(encoding="utf-8"))["servers"])
    perfiles = {p.stem for p in (ROOT / "config/cli_profiles").glob("*.yaml")}
    for p in cat:
        assert p["skills"], f"{p['id']} sin skills"
        assert set(p["connectors"]) <= servidores, f"{p['id']}: conector inexistente {set(p['connectors']) - servidores}"
        assert set(p["cli"]) <= perfiles, f"{p['id']}: CLI inexistente"
    for md in PLUG.glob("*/skills/*/SKILL.md"):
        assert spec.parse_skill_file(md).ok, md


def _reg(tmp_path, modes=None):
    reg = SkillRegistry(ROOT / "config/skills", tmp_path / "u")
    dirs = [(Path(p["dir"]) / "skills", p["id"], tuple(modes or p["modes"])) for p in _andromeda()]
    reg.set_extra_dirs(dirs)
    return reg


def test_skills_de_plugins_sin_choques_de_id(tmp_path):
    reg = SkillRegistry(ROOT / "config/skills", tmp_path / "u")
    base = set(reg.skills)
    reg = _reg(tmp_path)
    assert base < set(reg.skills) and len(reg.skills) == len(base) + len(list(PLUG.glob("*/skills/*/SKILL.md")))


def test_match_respeta_el_modo(tmp_path):
    reg = _reg(tmp_path)
    q = "prepara el runbook operativo de mantenimiento del servidor"
    assert "runbook" in [s.id for s in reg.match(q, k=2, mode="code")]
    reg = _reg(tmp_path, modes=("chat",))                          # el usuario limita los plugins a Chat
    assert "runbook" not in [s.id for s in reg.match(q, k=3, mode="code")]
    assert "runbook" in [s.id for s in reg.match(q, k=3, mode="chat")]


def test_modo_por_contextvar(tmp_path):
    reg = _reg(tmp_path, modes=("chat",))
    set_mode("code")
    try:
        assert "runbook" not in [s.id for s in reg.match("prepara el runbook operativo de mantenimiento del servidor", k=3)]
    finally:
        set_mode(None)
    assert CURRENT_MODE.get() is None


def test_skill_sin_campo_vale_para_ambos(tmp_path):
    reg = SkillRegistry(ROOT / "config/skills", tmp_path / "u")
    assert all(skill_modes(s) == ("chat", "code") for s in reg.skills.values())


def _app(tmp_path):
    from app.routes import mcp as mcp_routes
    from app.routes import plugins as pr

    class S:
        memory_db_path = str(tmp_path / "memory.db")
    app = FastAPI()
    app.state.settings = S()
    app.state.plugins_dir = PLUG
    app.state.skill_registry = SkillRegistry(ROOT / "config/skills", tmp_path / "u")
    app.include_router(pr.router)
    app.include_router(mcp_routes.router, prefix="/api/mcp")
    return app, TestClient(app)


def test_api_plugins_activar_y_desactivar(tmp_path):
    app, c = _app(tmp_path)
    ps = {p["id"]: p for p in c.get("/api/plugins").json()["plugins"]}
    assert ps["desarrollo-web"]["enabled"] and not ps["operaciones"]["enabled"]          # por defecto
    n0 = len(app.state.skill_registry.skills)
    r = c.post("/api/plugins/operaciones", json={"enabled": True, "modes": ["code"]}).json()
    assert r["enabled"] and r["modes"] == ["code"]
    assert "runbook" in app.state.skill_registry.skills and len(app.state.skill_registry.skills) > n0
    assert json.loads((tmp_path / "plugins_state.json").read_text())["operaciones"]["modes"] == ["code"]
    c.post("/api/plugins/operaciones", json={"enabled": False})
    assert "runbook" not in app.state.skill_registry.skills
    assert c.post("/api/plugins/no-existe", json={"enabled": True}).status_code == 404


def test_api_cli_lista_perfiles(tmp_path):
    _app_, c = _app(tmp_path)
    d = c.get("/api/mcp/cli").json()
    ids = {p["id"] for p in d["profiles"]}
    assert {"aws", "gh", "git", "docker", "kubectl", "gcloud", "az", "ollama"} <= ids and d["execution"] == ("enabled" if d["sandbox"] != "none" else "disabled")


@pytest.mark.parametrize("perfil", ["gh", "git", "docker", "kubectl", "gcloud", "az", "ollama", "aws"])
def test_perfiles_cli_solo_lectura(perfil):
    from app.mcp.cli_policy import load_profile
    p = load_profile(perfil)
    assert p and p["binary"] and p.get("deny") and p.get("allow") and p.get("env_allow")
    assert "PATH" in p["env_allow"] and not any("SECRET" in e or "TOKEN" in e for e in p["env_allow"])


@pytest.mark.parametrize("q,esperada", [
    ("revisa este código y dime qué puerto usa andromeda", "code-review"),
    ("escribe un correo a mi jefe pidiendo vacaciones", "redaccion-de-correo"),
    ("crea una página web responsive para una tienda con carrito", "diseno-web"),
    ("hazme una presentación de diapositivas sobre ventas del trimestre", "presentacion"),
])
def test_todos_los_plugins_activos_no_rompen_las_skills_de_fabrica(tmp_path, q, esperada):
    """Con un umbral fijo de «palabra común», al activar todos los plugins «revisa» dejaba de distinguir y code-review no saltaba."""
    reg = _reg(tmp_path)
    assert reg.match(q, k=1)[0].id == esperada


def test_saludo_no_activa_nada(tmp_path):
    assert _reg(tmp_path).match("hola qué tal", k=2) == []
