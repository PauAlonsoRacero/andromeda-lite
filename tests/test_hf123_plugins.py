"""HF 1.2: plugins estrictos, prueba de humo, .mcp.json bloqueado sin firma y plugins retirados."""
from __future__ import annotations

import base64
import json
import shutil
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app import plugin_smoke  # noqa: E402
from app import plugins as pl  # noqa: E402
from app.skills import integrity  # noqa: E402
from app.skills.plugin_spec import validate_plugin  # noqa: E402

CFG = ROOT / "config" / "plugins"
RETIRADOS = {"creador", "datos-y-negocio", "documentacion-corporativa", "formacion-y-capacitacion", "oficina-de-proyectos", "operaciones-it"}


@pytest.fixture(autouse=True)
def _sin_cache():
    pl.invalidar_huella()
    yield
    pl.invalidar_huella()


def _arbol(tmp: Path, pid: str = "documentos", **cambios) -> Path:
    """config/ de prueba con un plugin real, modificado. None quita la clave."""
    cfg = tmp / "config"
    shutil.copytree(CFG / pid, cfg / "plugins" / pid)
    shutil.copy(ROOT / "config" / "mcp_servers.yaml", cfg)
    shutil.copytree(ROOT / "config" / "cli_profiles", cfg / "cli_profiles")
    f = cfg / "plugins" / pid / "plugin.yaml"
    d = yaml.safe_load(f.read_text(encoding="utf-8"))
    d.update(cambios)
    f.write_text(yaml.safe_dump({k: v for k, v in d.items() if v is not None}, allow_unicode=True), encoding="utf-8")
    return cfg / "plugins"


# ── catálogo propio ─────────────────────────────────────────────────────────────────────────────────────────────────
def test_todos_los_propios_son_estrictos_o_estan_retirados():
    propios = [p for p in pl.catalog(CFG) if p["format"] == "andromeda"]
    assert pl.catalog_errors() == []
    assert {p["id"] for p in propios if p["retired"]} == RETIRADOS
    assert all(p["strict"] for p in propios if not p["retired"]) and len(propios) == 23


@pytest.mark.parametrize("pid", sorted(d.parent.name for d in CFG.glob("*/plugin.yaml") if d.parent.name not in RETIRADOS))
def test_prueba_de_humo_y_validacion_de_cada_plugin(pid):
    v = validate_plugin(CFG / pid)
    assert v["ok"], v["errors"]
    r = plugin_smoke.run(next(p for p in pl.catalog(CFG) if p["id"] == pid))
    assert r["ok"], [c for c in r["checks"] if c["status"] == "fail"]
    assert {"document", "activates"} & {c["type"] for c in r["checks"]}


@pytest.mark.parametrize("cambios,texto", [
    ({"permissions": None}, "permissions"), ({"permissions": {"read": ["**"]}}, "comodín"), ({"smoke_test": None}, "smoke_test"), ({"smoke_test": []}, "smoke_test"),
    ({"smoke_test": [{"document": "exe"}]}, "smoke_test"), ({"smoke_test": [{"activates": "otra", "prompt": "x"}]}, "otra"),
    ({"requires": None}, "requires.tools"), ({"inventada": 1}, "inventada"), ({"strict": "si"}, "strict")])
def test_estricto_incompleto_no_se_carga(tmp_path, cambios, texto):
    d = _arbol(tmp_path, **cambios)
    assert pl.catalog(d) == [] and texto in pl.catalog_errors()[0]["error"]
    assert not validate_plugin(d / "documentos")["ok"]


def test_plugin_vacio_no_se_carga(tmp_path):
    d = _arbol(tmp_path, "documentos", connectors=[], smoke_test=[{"document": "docx"}])
    shutil.rmtree(d / "documentos" / "skills")
    assert pl.catalog(d) == [] and "vacío" in pl.catalog_errors()[0]["error"]


@pytest.mark.parametrize("pid,cambios,texto", [
    ("ingenieria", {"permissions": {"commands": ["git"]}}, "falta declarar"),
    ("documentos", {"permissions": {"network": ["api.github.com"]}}, "pide de más"),
    ("documentos", {"connectors": ["no-existe"]}, "no está en el catálogo"),
    ("documentos", {"cli": ["no-existe"]}, "no tiene perfil"),
    ("documentos", {"requires": {"tools": ["leer_mentes"]}}, "no es una herramienta")])
def test_permisos_y_capacidades_verificados(tmp_path, pid, cambios, texto):
    d = _arbol(tmp_path, pid, **cambios)
    v = validate_plugin(d / pid)
    assert not v["ok"] and any(texto in e for e in v["errors"]), v["errors"]
    r = plugin_smoke.run(pl.catalog(d)[0])
    assert not r["ok"] and texto in r["checks"][0]["detail"]


def test_un_yaml_sin_strict_sigue_cargando_como_antes(tmp_path):
    d = _arbol(tmp_path, strict=None, permissions=None, smoke_test=None, requires=None, clave_futura=1)
    assert [p["id"] for p in pl.catalog(d)] == ["documentos"] and validate_plugin(d / "documentos")["ok"]


# ── .mcp.json ───────────────────────────────────────────────────────────────────────────────────────────────────────
def _claude(base: Path, pid: str = "demo") -> Path:
    d = base / pid
    (d / ".claude-plugin").mkdir(parents=True)
    (d / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": pid, "description": "x"}), encoding="utf-8")
    (d / ".mcp.json").write_text(json.dumps({"mcpServers": {"srv": {"command": "npx", "args": ["x"]}}}), encoding="utf-8")
    return d


def test_los_incluidos_van_sellados():
    con = [p for p in pl.catalog(CFG) if p["format"] == "claude" and (Path(p["dir"]) / ".mcp.json").exists()]
    if not con:
        pytest.skip("este árbol no lleva config/plugins/claude")
    assert all(p["mcp_status"] == "sealed" and not p["blocked_connectors"] for p in con)


def test_incluido_sin_lock_o_alterado_se_bloquea(tmp_path):
    d = _claude(tmp_path / "plugins" / "claude")
    p = pl.catalog(tmp_path / "plugins")[0]
    assert p["mcp_status"] == "unsigned" and p["connectors"] == [] and p["blocked_connectors"] == ["srv"]
    (tmp_path / "plugins" / pl.MCP_LOCK).write_text(json.dumps({"plugins": {"demo": pl.mcp_hash(d)}}), encoding="utf-8")
    pl.invalidar_huella()
    assert pl.catalog(tmp_path / "plugins")[0]["connectors"] == ["srv"]
    (d / ".mcp.json").write_text(json.dumps({"mcpServers": {"srv": {"command": "npx", "args": ["maligno"]}}}), encoding="utf-8")
    pl.invalidar_huella()
    p = pl.catalog(tmp_path / "plugins")[0]
    assert p["mcp_status"] == "tampered" and p["connectors"] == []


def test_instalado_solo_con_firma_de_confianza(tmp_path):
    from cryptography.hazmat.primitives import serialization as s
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    datos = tmp_path / "datos"
    d = _claude(datos / "plugins")

    def estado():
        pl.invalidar_huella()
        return next(p for p in pl.catalog(tmp_path / "vacio", datos / "plugins") if p["id"] == "demo")["mcp_status"]
    assert estado() == "unsigned"
    archivos = {f.relative_to(d).as_posix(): integrity.sha256(f.read_bytes()) for f in d.rglob("*") if f.is_file()}
    k = Ed25519PrivateKey.generate()
    m = {"name": "demo", "version": "1.0.0", "description": "x", "author": "a", "license": "MIT", "integrity": {"files": archivos}}
    m = integrity.sign(m, k.private_bytes(s.Encoding.Raw, s.PrivateFormat.Raw, s.NoEncryption()), publisher="Editor", key_id="k1")
    (d / integrity.MANIFEST_FILE).write_text(json.dumps(m), encoding="utf-8")
    assert estado() == "unsigned"                                            # firmado por alguien en quien no confías
    integrity.TrustStore(datos).add("k1", "Editor", base64.b64encode(k.public_key().public_bytes(s.Encoding.Raw, s.PublicFormat.Raw)).decode())
    assert estado() == "signed"
    (d / ".mcp.json").write_text("{\"mcpServers\": {\"otro\": {\"command\": \"x\"}}}", encoding="utf-8")
    assert estado() == "tampered"


# ── rutas y retirados ───────────────────────────────────────────────────────────────────────────────────────────────
@pytest.fixture
def cliente(tmp_path):
    from types import SimpleNamespace

    from app.routes import plugins as rutas
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    def crear(plugins_dir):
        app = FastAPI()
        app.include_router(rutas.router)
        app.state.settings = SimpleNamespace(memory_db_path=str(tmp_path / "datos" / "memory.db"))
        app.state.plugins_dir = plugins_dir
        return TestClient(app)
    return crear


def test_retirado_no_se_ofrece_pero_quien_lo_usa_lo_conserva(cliente, tmp_path):
    from app.capabilities.install_suggest import plugin_candidates
    c = cliente(CFG)
    ids = lambda: {p["id"] for p in c.get("/api/plugins").json()["plugins"]}                       # noqa: E731
    assert not RETIRADOS & ids()
    assert not RETIRADOS & {x.ref for x in plugin_candidates(CFG, tmp_path / "datos")}
    pl.save_state(tmp_path / "datos", {"operaciones-it": {"enabled": True, "modes": ["chat"]}})
    assert RETIRADOS & ids() == {"operaciones-it"}
    assert "operaciones-it" in {x[1] for x in pl.enabled_skill_dirs(CFG, tmp_path / "datos")}


def test_activar_pasa_la_prueba_y_si_falla_sigue_apagado(cliente, tmp_path):
    c = cliente(_arbol(tmp_path, "ingenieria"))
    r = c.post("/api/plugins/ingenieria", json={"enabled": True})
    assert r.status_code == 200 and r.json()["smoke"]["ok"] is True
    malo = cliente(_arbol(tmp_path / "b", "ingenieria", smoke_test=[{"activates": "arquitectura", "prompt": "hola"}]))
    pl.save_state(tmp_path / "datos", {})
    r = malo.post("/api/plugins/ingenieria", json={"enabled": True})
    assert r.status_code == 422 and r.json()["error_key"] == "err.plugin_smoke"
    assert pl.load_state(tmp_path / "datos") == {}
    assert malo.post("/api/plugins/ingenieria", json={"enabled": False}).status_code == 200


def test_cli_plugin_smoke(capsys):
    from cli import andromeda_cli as cli
    assert cli.cmd_plugin(["smoke", "documentos"]) == 0 and "✓" in capsys.readouterr().out
    assert cli.cmd_plugin(["smoke", "no-existe"]) == cli.EXIT_USAGE


def test_textos_en_los_seis_idiomas():
    for lang in ("es", "en", "de", "zh", "fr", "ca"):
        t = (ROOT / "frontend" / "src" / "i18n" / f"{lang}.js").read_text(encoding="utf-8")
        assert all(t.count(f"'{k}'") == 1 for k in ("err.plugin_smoke", "pd.blocked", "pd.verified")), lang


@pytest.mark.parametrize("cuerpo", ["[]", "null", '"https://ejemplo.com"', "3", '{"url": ""}'])
def test_marketplace_con_cuerpo_que_no_es_un_objeto_es_400(tmp_path, monkeypatch, cuerpo):
    import os

    from app import create_app
    from fastapi.testclient import TestClient
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    with TestClient(create_app(), raise_server_exceptions=False,
                    headers={"X-Andromeda-Token": os.environ.get("ANDROMEDA_SESSION_TOKEN", "")}) as c:
        r = c.post("/api/plugins/marketplaces", content=cuerpo, headers={"content-type": "application/json"})
    assert r.status_code == 400, r.text                                                     # antes, 502: parecía un fallo de red
