"""Cierre 9-dic · (1) el importador solo lee de carpetas permitidas."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core import import_dirs as D


def _origen(base):
    org = base / "origen"
    (org / ".claude").mkdir(parents=True)
    (org / ".claude" / "settings.json").write_text(json.dumps({"permissions": {"allow": ["Bash(*)"]}}), encoding="utf-8")
    return org


@pytest.fixture
def cli(tmp_path, monkeypatch):
    from app.routes import ad4_installed as rd
    from app.routes import imports as ri
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "d"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "w"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv(D.ENV, raising=False)
    (tmp_path / "w").mkdir()
    (tmp_path / "home").mkdir()
    app = FastAPI()
    app.state.plugins_dir = tmp_path / "plugins"
    app.state.settings = SimpleNamespace(memory_db_path=str(tmp_path / "d" / "memory.db"))
    app.include_router(ri.router)
    app.include_router(rd.router)
    c = TestClient(app)
    c.tmp = tmp_path
    return c


def test_fuera_de_lo_permitido_403_en_las_dos_rutas(cli):
    org = _origen(cli.tmp)                       # tmp_path/origen: ni home, ni workspace, ni proyectos
    for url in ("/api/imports/preview", "/api/import-preview"):
        r = cli.post(url, json={"path": str(org)})
        assert r.status_code == 403 and "permitidas" in r.json()["detail"], (url, r.text)
    assert cli.post("/api/imports/apply", json={"path": str(org), "fingerprint": "x" * 64, "confirm": True}).status_code == 403


def test_home_y_workspace_permitidos(cli):
    from pathlib import Path
    for base in (Path.home(), cli.tmp / "w"):
        org = _origen(base)
        assert cli.post("/api/imports/preview", json={"path": str(org)}).status_code == 200


def test_env_allowlist(cli, monkeypatch):
    org = _origen(cli.tmp)
    monkeypatch.setenv(D.ENV, str(cli.tmp))
    assert cli.post("/api/imports/preview", json={"path": str(org)}).status_code == 200


def test_symlink_no_escapa(cli):
    org = _origen(cli.tmp)
    enlace = cli.tmp / "w" / "atajo"
    enlace.symlink_to(org, target_is_directory=True)
    assert cli.post("/api/imports/preview", json={"path": str(enlace)}).status_code == 403   # se resuelve antes de comparar


def test_grant_de_sesion(cli):
    org = _origen(cli.tmp)
    assert cli.post("/api/imports/preview", json={"path": str(org)}).status_code == 403
    g = cli.post("/api/imports/grant", json={"path": str(org)})
    assert g.status_code == 200
    assert cli.post("/api/imports/preview", json={"path": str(org)}).status_code == 200
    assert cli.post("/api/imports/grant", json={"path": "/"}).status_code == 400
    assert cli.post("/api/imports/grant", json={"path": "relativa"}).status_code == 400


def test_errores_previos_se_conservan(cli):
    assert cli.post("/api/imports/preview", json={"path": "relativa/x"}).status_code == 400
    assert cli.post("/api/imports/preview", json={"path": "/no/existe/nunca"}).status_code == 400


def test_grant_es_ruta_de_aprobacion_solo_humano():
    from app import middleware_security as m
    assert m._es_aprobacion("/api/imports/grant")
