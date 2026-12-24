"""Catálogo de Claude dentro de Andromeda (07/11/2026): 78 plugins de Anthropic incluidos en su formato original, directorio de
276 plugins de terceros (instalación bajo demanda) y 103 conectores. Antes de esta ronda Andromeda no leía el formato de Claude."""
import json
from pathlib import Path

import pytest

from app import plugins as pl
from app.skills.loader import SkillRegistry

ROOT = Path(__file__).resolve().parent.parent
PDIR = ROOT / "config" / "plugins"


def test_formato_de_claude_se_lee_tal_cual():
    cat = {p["id"]: p for p in pl.catalog(PDIR)}
    claude = [p for p in cat.values() if p["format"] == "claude"]
    assert len(claude) >= 77                                          # sin claude-security: su licencia no permite redistribuirlo
    sb = cat["small-business"]
    assert len(sb["skills"]) == 32 and len(sb["connectors"]) == 35 and sb["modes"] == ["chat"]
    assert cat["code-review"]["commands"] and cat["code-review"]["modes"] == ["code"]
    assert cat["anthropic-skills"]["modes"] == ["chat", "code"] and "docx" in cat["anthropic-skills"]["skills"]
    assert not any(p["default_enabled"] for p in claude)            # nada de Claude se activa solo
    assert (PDIR / "claude" / "NOTICE.md").exists()


def test_todas_las_skills_cargan_sin_errores(tmp_path):
    cat = pl.catalog(PDIR)
    pl.save_state(tmp_path, {p["id"]: {"enabled": True} for p in cat})
    reg = SkillRegistry(ROOT / "config" / "skills")
    n = reg.set_extra_dirs(pl.enabled_skill_dirs(PDIR, tmp_path))
    assert n >= 217 and reg.load_errors == []
    # Claude acepta name ≠ carpeta: se normaliza en memoria y se conserva el nombre visible
    assert reg.skills["contact-center"].name == "build-zoom-contact-center-app"
    # misma skill en dos plugins → «plugin:skill»
    assert any(":" in i for i in reg.skills) and "code-review" in reg.skills
    # los comandos de Claude solo se activan con /nombre
    cmds = [s for s in reg.skills.values() if s.metadata.get("andromeda-kind") == "command"]
    assert len(cmds) >= 40 and all(s.metadata.get("andromeda-auto") == "false" for s in cmds)
    # activar todo no cambia lo que ya funcionaba en castellano
    assert [s.id for s in reg.match("revisa este código y dime qué puerto usa andromeda")] == ["code-review"]


def test_directorio_de_terceros_y_conectores():
    d = json.loads((ROOT / "config" / "claude_directory.json").read_text(encoding="utf-8"))
    assert len(d["plugins"]) >= 250 and len(d["connectors"]) >= 100
    assert all(p["source"].get("url", "").startswith("https://") for p in d["plugins"])
    ids = {p["id"] for p in pl.catalog(PDIR)}
    assert not ids & {p["id"] for p in d["plugins"]}                  # lo incluido no se repite en el directorio
    assert set(d["categories"]) >= {"engineering", "code", "files", "databases", "finance", "marketing", "sales"}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    from fastapi.testclient import TestClient
    from app import create_app
    with TestClient(create_app()) as c:
        yield c


def test_ficha_de_plugin(client):
    d = client.get("/api/plugins/small-business").json()
    from pathlib import Path
    en_disco = len(list((Path(__file__).resolve().parents[1] / "config/plugins/claude/small-business/skills").glob("*/SKILL.md")))
    assert d["readme"].startswith("#") and len(d["skills_detail"]) == en_disco > 0 and len(d["connectors_detail"]) == 35
    assert {"status", "url", "type"} <= set(d["connectors_detail"][0]) and "README.md" in d["files"]
    f = client.get("/api/plugins/small-business/file", params={"path": "README.md"}).json()
    assert f["binary"] is False and "Small Business" in f["content"]
    assert client.get("/api/plugins/small-business/file", params={"path": "../../../pyproject.toml"}).status_code == 404
    assert client.get("/api/plugins/no-existe").status_code == 404


def test_modos_tres_estados(client):
    for modes in (["chat"], ["chat", "code"], ["code"]):
        r = client.post("/api/plugins/design", json={"enabled": True, "modes": modes}).json()
        assert r["modes"] == modes and r["enabled"] is True
    r = client.post("/api/plugins/design", json={"modes": ["chat"]}).json()    # cambiar el modo no desactiva
    assert r["enabled"] is True


def test_instalar_solo_desde_el_directorio_y_https(client):
    assert client.post("/api/plugins/install", json={"id": "no-existe"}).status_code == 404
    assert client.delete("/api/plugins/small-business").status_code == 404     # los incluidos no se borran
    d = client.get("/api/plugins/directory").json()
    assert len(d["plugins"]) >= 250 and "installed" in d["plugins"][0]


def test_conector_del_directorio_entra_desactivado_y_sin_aprobar(client):
    d = client.get("/api/mcp/directory").json()
    assert len(d["connectors"]) >= 100
    c = next(x for x in d["connectors"] if x.get("url"))
    r = client.post(f"/api/mcp/directory/{c['id']}/add").json()
    assert r["added"]
    imp = {s["id"]: s for s in client.get("/api/mcp/imported").json()["servers"]}
    s = imp[r["added"][0]]
    assert s["approved"] is False and s["command"][:3] == ["npx", "-y", "mcp-remote@0.15.1"] and s["pin"] == "pinned"
