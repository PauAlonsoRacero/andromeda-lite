"""Panel Privacidad y seguridad (1.4): el endpoint refleja el estado real y no se queda sin cubrir ningún control."""
from _i18n import i18n_text  # VIS-11: textos en frontend/src/i18n/<idioma>.js
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "frontend/src"
GROUPS = {"network", "local", "secrets", "agent", "extend", "memory"}
ANALYTICS = ("sentry.io", "posthog", "segment.io", "segment.com", "google-analytics", "googletagmanager", "mixpanel", "amplitude",
             "datadoghq", "bugsnag", "hotjar", "clarity.ms", "plausible.io")


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "data")); monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("ANDROMEDA_ENVIRONMENT", "test"); monkeypatch.setenv("ANDROMEDA_RATE_LIMIT", "0"); monkeypatch.setenv("ANDROMEDA_SECRETS_BACKEND", "file")
    (tmp_path / "ws").mkdir()
    from app import create_app
    with TestClient(create_app()) as c:
        yield c


def test_overview_cubre_todos_los_grupos_y_estados_validos(client):
    j = client.get("/api/security/overview").json()
    ids = [c["id"] for c in j["controls"]]
    assert len(ids) == len(set(ids)) >= 25
    assert {c["group"] for c in j["controls"]} == GROUPS
    assert {c["state"] for c in j["controls"]} <= {"on", "off", "warn", "info"}
    assert sum(j["summary"].values()) == len(ids)


def test_el_estado_sigue_a_la_configuracion_real(client, monkeypatch):
    by = lambda: {c["id"]: c for c in client.get("/api/security/overview").json()["controls"]}
    assert by()["keys"]["state"] == "warn" and by()["keys"]["params"]["mode"] == "file"       # sin llavero: se dice, no se disimula
    assert by()["loopback"]["state"] == "on"
    monkeypatch.setenv("ANDROMEDA_ALLOW_REMOTE", "1")
    assert by()["loopback"]["state"] == "warn"
    monkeypatch.setenv("ANDROMEDA_RATE_LIMIT", "1")
    assert by()["rate_limit"]["state"] == "on"
    monkeypatch.setenv("ANDROMEDA_SANDBOX", "off")
    assert by()["sandbox"]["state"] == "off"
    # con el inicio de sesión exigido la propia API pide token, así que se comprueba la función que arma el informe
    from types import SimpleNamespace
    from app.routes import security
    monkeypatch.setenv("ANDROMEDA_AUTH_REQUIRED", "1")
    fake = SimpleNamespace(app=client.app)
    assert {c["id"]: c for c in security.collect(fake)}["auth"]["state"] == "on"


def test_no_devuelve_secretos_ni_rutas_privadas(client):
    txt = client.get("/api/security/overview").text
    assert str(Path.home()) not in txt and "mcp_secrets" not in txt


def test_no_hay_dominios_de_analitica_en_el_codigo():
    for p in list((ROOT / "backend/app").rglob("*.py")) + list(SRC.rglob("*.js")) + list(SRC.rglob("*.jsx")) + [ROOT / "frontend/index.html"]:
        if "node_modules" in p.parts:
            continue
        txt = p.read_text(encoding="utf-8", errors="ignore").lower()
        for d in ANALYTICS:
            assert d not in txt, f"{p.relative_to(ROOT)} menciona {d}"


def test_cada_control_tiene_texto_en_los_6_idiomas(client):
    i18n = i18n_text()
    for c in client.get("/api/security/overview").json()["controls"]:
        for suf in ("t", "d"):
            k = f"sec.{c['id']}.{suf}"
            assert len(re.findall(rf"^\s+'{re.escape(k)}':", i18n, re.M)) == 6, k
    for g in GROUPS:
        assert len(re.findall(rf"^\s+'sec.g_{g}':", i18n, re.M)) == 6, g
