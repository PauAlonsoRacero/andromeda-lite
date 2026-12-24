"""VIS-12 (Plan Maestro v10): sin parpadeo de tema/diseño al arrancar y cada ajuste persiste tras reiniciar."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

RAIZ = Path(__file__).resolve().parents[1]
DIST = RAIZ / "frontend" / "dist" / "index.html"
pytestmark = pytest.mark.skipif(not DIST.exists(), reason="sin compilar la interfaz (npm run build)")


def _app(tmp_path, monkeypatch):
    from app import create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ANDROMEDA_MEMORY_DB_PATH", str(tmp_path / "memory.db"))   # otra prueba puede haberla dejado fijada
    monkeypatch.setenv("ANDROMEDA_FRONTEND_DIST", str(DIST.parent))         # la interfaz compilada la sirve el backend
    return TestClient(create_app())


def test_el_html_respeta_tema_e_idioma_y_conserva_el_diseno_antiguo_solo_en_disco(tmp_path, monkeypatch):
    with _app(tmp_path, monkeypatch) as c:
        tok = c.app.state.session_token
        for k, v in (("andromeda_theme", "light"), ("andromeda_design", "1.0"), ("andromeda_lang", "ca"), ("andromeda_compact", True)):
            assert c.put(f"/api/uistate/{k}", json={"value": v}, headers={"X-Andromeda-Token": tok}).status_code == 200
    with _app(tmp_path, monkeypatch) as c2:                                   # «reinicio»: otra instancia, mismo disco
        html = c2.get("/").text
        assert 'class="theme-light design-11 design-12 compact"' in html and 'data-first-paint="server"' in html
        assert '<html lang="ca"' in html
        st = c2.get("/api/uistate", headers={"X-Andromeda-Token": c2.app.state.session_token}).json()["state"]
        assert st["andromeda_theme"] == "light" and st["andromeda_design"] == "1.0" and st["andromeda_compact"] is True


def test_sin_ajustes_tema_oscuro_y_diseno_12(tmp_path, monkeypatch):
    """VIS-01: instalación nueva (sin ui_state.json) → diseño 1.2, que se apoya en 1.1."""
    with _app(tmp_path, monkeypatch) as c:
        assert 'class="theme-dark design-11 design-12"' in c.get("/").text


def test_instalacion_existente_sin_diseno_usa_la_misma_version_que_el_cliente(tmp_path, monkeypatch):
    (tmp_path / "ui_state.json").write_text(json.dumps({"andromeda_theme": "dark"}))
    with _app(tmp_path, monkeypatch) as c:
        assert 'class="theme-dark design-11 design-12"' in c.get("/").text


def test_valores_raros_no_llegan_al_html(tmp_path, monkeypatch):
    (tmp_path / "ui_state.json").write_text(json.dumps({"andromeda_theme": '"><script>alert(1)</script>', "andromeda_lang": "x\" onload=\""}))
    with _app(tmp_path, monkeypatch) as c:
        html = c.get("/").text
        assert "<script>alert(1)" not in html and 'onload="' not in html and 'class="theme-dark design-11 design-12"' in html


def test_cada_ajuste_persistente_se_guarda_en_disco_con_el_token():
    """Las escrituras de ajustes van por fetch PUT /api/uistate; session.js envuelve fetch y añade el token a todo
    método con efectos (la protección CSRF la hace el backend con ese token)."""
    st = (RAIZ / "frontend/src/stores/settings.js").read_text(encoding="utf-8")
    assert "method: 'PUT'" in st and "/api/uistate/" in st
    se = (RAIZ / "frontend/src/services/session.js").read_text(encoding="utf-8")
    assert "window.fetch" in se and "X-Andromeda-Token" in se
    idx = (RAIZ / "frontend/src/index.jsx").read_text(encoding="utf-8")
    assert idx.index("import './services/session.js'") < idx.index("loadLang")


@pytest.mark.parametrize("clave", ["andromeda_theme", "andromeda_design", "andromeda_lang", "andromeda_accent", "andromeda_bg_style",
                                    "andromeda_ui_scale", "andromeda_embed_auto_download", "andromeda_ollama_autostart"])
def test_ajustes_sobreviven_al_reinicio(tmp_path, monkeypatch, clave):
    with _app(tmp_path, monkeypatch) as c:
        h = {"X-Andromeda-Token": c.app.state.session_token}
        assert c.put(f"/api/uistate/{clave}", json={"value": "x-valor"}, headers=h).status_code == 200
        assert c.put(f"/api/uistate/{clave}", json={"value": "malo"}, headers={"X-Andromeda-Token": "token-falso"}).status_code == 403   # CSRF: token ajeno no escribe
    with _app(tmp_path, monkeypatch) as c2:
        h2 = {"X-Andromeda-Token": c2.app.state.session_token}
        assert c2.get(f"/api/uistate/{clave}", headers=h2).json()["value"] == "x-valor"
