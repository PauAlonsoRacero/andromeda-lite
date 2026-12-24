"""Fase 9.7.3 · la UI para reaprobar herramientas MCP bloqueadas existe, usa las rutas reales y está en 6 idiomas."""
from _i18n import i18n_text  # VIS-11: textos en frontend/src/i18n/<idioma>.js
import re
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
KEYS = ("mcp.changes_title", "mcp.changes_hint", "mcp.change_new", "mcp.change_changed", "mcp.change_approve")


def test_el_panel_usa_las_rutas_de_cambios():
    src = (ROOT / "frontend/src/components/MCPPanel.jsx").read_text()
    assert "/api/mcp/changes'" in src and "/api/mcp/changes/approve" in src
    assert "approveChange(r.sid, r.name, r.fp)" in src and "<pre" in src    # diff antes de aprobar; V2-MCP-01: se aprueba la huella mostrada (CAS)


def test_textos_en_los_seis_idiomas():
    i18n = i18n_text()
    for k in KEYS:
        assert len(re.findall(r"'%s':" % re.escape(k), i18n)) == 6, k


def test_las_rutas_responden_sin_gestor(tmp_path, monkeypatch):
    from app import create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    with TestClient(create_app()) as c:
        r = c.get("/api/mcp/changes")
        assert r.status_code == 200 and "servers" in r.json()
        assert c.post("/api/mcp/changes/approve", json={"server": "x", "tool": "y"}).status_code == 404
