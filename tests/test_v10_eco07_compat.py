"""ECO-07: compatibilidad de componentes de plugins (Claude). Agentes → perfiles de subagente, hooks → apagados, estilos → estilos de
salida; lo no portable se declara. Nada se activa sin aprobación."""
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.agent import subagents  # noqa: E402
from app.core import styles  # noqa: E402
from app.skills import compat  # noqa: E402

DEMO = Path(__file__).parent / "fixtures" / "plugins" / "compat-demo"


def _by(rep, kind):
    return {c["name"]: c for c in rep["components"] if c["kind"] == kind}


def test_informe_cubre_todos_los_componentes():
    rep = compat.report(DEMO)
    assert _by(rep, "skill")["resumir"]["support"] == "supported"
    assert _by(rep, "command")["saluda"]["support"] == "supported"
    ag = _by(rep, "agent")["revisor"]
    assert ag["support"] == "mapped" and ag["target"] == "perfil de subagente" and ag["approved"] is False
    assert "Bash" in ag["dropped"] and "Write" in ag["dropped"] and ag["tools"] == ["read_file", "search_files", "find_files"]
    assert _by(rep, "hook")["PostToolUse"]["support"] == "disabled"
    st = _by(rep, "style")["breve"]
    assert st["support"] == "mapped" and st["target"] == "estilo de salida"
    assert _by(rep, "mcp")["docs"]["support"] == "disabled"
    assert _by(rep, "script")["resumir/scripts/run.py"]["support"] == "disabled"
    assert _by(rep, "other")[".lsp.json"]["support"] == "not_portable"
    c = rep["counts"]
    assert c["supported"] == 2 and c["mapped"] == 2 and c["disabled"] == 3 and c["not_portable"] == 1
    assert rep["activates_nothing"] is True


def test_informe_sin_componentes_extra(tmp_path):
    (tmp_path / "skills" / "a").mkdir(parents=True)
    (tmp_path / "skills" / "a" / "SKILL.md").write_text("---\nname: a\ndescription: d\n---\nx\n", encoding="utf-8")
    rep = compat.report(tmp_path)
    assert [c["kind"] for c in rep["components"]] == ["skill"]


def test_preparar_escribe_pendientes_validos_y_no_activa(tmp_path):
    out = compat.stage(DEMO, "compat-demo", tmp_path)
    base = tmp_path / "plugin_compat" / "compat-demo"
    specs = subagents.load(base / "agents")                                  # el perfil generado cumple el formato de subagentes
    assert list(specs) == ["revisor"] and specs["revisor"].tools == ["read_file", "search_files", "find_files"]
    assert specs["revisor"].model_level == "strong" and "revisor" in specs["revisor"].prompt.lower()
    assert json.loads((base / "hooks.disabled.json").read_text(encoding="utf-8"))["PostToolUse"]
    assert (base / "styles" / "plug-compat-demo-breve.json").exists()
    assert out["staged"] == {"agents": ["revisor"], "styles": ["plug-compat-demo-breve"], "hooks": ["PostToolUse"]}
    assert compat.approved_agents(tmp_path) == {} and compat.approved_styles(tmp_path) == {}      # nada aprobado = nada activo


def test_aprobar_activa_solo_agentes_y_estilos_nunca_hooks(tmp_path):
    compat.stage(DEMO, "compat-demo", tmp_path)
    assert compat.approve("compat-demo", "agent", "revisor", tmp_path)["ok"] is True
    assert compat.approve("compat-demo", "style", "plug-compat-demo-breve", tmp_path)["ok"] is True
    assert compat.approve("compat-demo", "hook", "PostToolUse", tmp_path)["ok"] is False          # los hooks no se pueden activar
    assert compat.approve("compat-demo", "agent", "../x", tmp_path)["ok"] is False
    assert compat.approve("compat-demo", "agent", "no-existe", tmp_path)["ok"] is False
    ag = compat.approved_agents(tmp_path)
    assert list(ag) == ["revisor"] and ag["revisor"].tools == ["read_file", "search_files", "find_files"]
    assert "dos frases" in compat.approved_styles(tmp_path)["plug-compat-demo-breve"]
    rep = compat.report(DEMO, "compat-demo", tmp_path)
    assert _by(rep, "agent")["revisor"]["approved"] is True
    compat.revoke("compat-demo", "agent", "revisor", tmp_path)
    assert compat.approved_agents(tmp_path) == {}


def test_un_agente_importado_nunca_gana_permisos():
    """Aunque el agente pida Bash/Write, el perfil solo lleva herramientas de lectura y allowed_tools lo recorta al padre."""
    spec = compat.agent_to_spec("x", "---\nname: x\ndescription: d\ntools: Bash, Write, Edit, WebFetch\n---\nhaz cosas\n")[0]
    assert spec["tools"] == []


def test_estilo_aprobado_llega_al_directive(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    compat.stage(DEMO, "compat-demo", tmp_path)
    assert styles.style_directive("plug-compat-demo-breve") == ""                                   # sin aprobar no se aplica
    compat.approve("compat-demo", "style", "plug-compat-demo-breve", tmp_path)
    assert "dos frases" in styles.style_directive("plug-compat-demo-breve")
    assert styles.style_directive("concise").startswith("Response style: concise")                  # los propios siguen igual


@pytest.fixture()
def cli(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "d"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "w"))
    (tmp_path / "w").mkdir()
    import shutil
    ud = tmp_path / "d" / "plugins"
    ud.mkdir(parents=True)
    shutil.copytree(DEMO, ud / "compat-demo")
    from app import create_app
    app = create_app()
    with TestClient(app, base_url="http://127.0.0.1:8771") as c:
        c.headers.update({"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"})
        yield c


def test_rutas_informe_preparar_aprobar(cli):
    rep = cli.get("/api/plugins/compat-demo/compat").json()
    assert rep["counts"]["mapped"] == 2 and rep["activates_nothing"] is True
    assert cli.post("/api/plugins/compat-demo/compat/stage").json()["staged"]["agents"] == ["revisor"]
    assert cli.post("/api/plugins/compat-demo/compat/approve", json={"kind": "hook", "name": "PostToolUse"}).status_code == 400
    ok = cli.post("/api/plugins/compat-demo/compat/approve", json={"kind": "agent", "name": "revisor"})
    assert ok.status_code == 200
    rep = cli.get("/api/plugins/compat-demo/compat").json()
    assert [c for c in rep["components"] if c["kind"] == "agent"][0]["approved"] is True
    assert cli.post("/api/plugins/compat-demo/compat/revoke", json={"kind": "agent", "name": "revisor"}).status_code == 200
    assert cli.get("/api/plugins/no-existe/compat").status_code == 404
