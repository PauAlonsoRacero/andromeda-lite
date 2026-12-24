"""F47 — Instalar un runtime nunca ocurre sin que el usuario vea y confirme el comando."""
import asyncio
import inspect

import pytest
from fastapi.testclient import TestClient

from app import create_app
from app.mcp import runtime_installer as ri


@pytest.fixture
def espia(monkeypatch):
    """Sustituye _run y registra qué se habría ejecutado."""
    llamadas = []

    async def fake_run(cmd, timeout=240.0):
        llamadas.append(list(cmd))
        return True, "ok"

    monkeypatch.setattr(ri, "_run", fake_run)
    monkeypatch.setattr(ri, "is_available", lambda rt: False)
    monkeypatch.setattr(ri, "_real_python", lambda: "/usr/bin/python3")
    return llamadas


def test_no_quedan_tuberias_curl_sh_ni_irm_iex():
    src = inspect.getsource(ri)
    for prohibido in ("curl -LsSf", "| sh", "| iex", "irm https"):
        assert prohibido not in src, f"instalación remota sin verificar: {prohibido!r}"


def test_sin_confirmacion_no_se_ejecuta_nada(espia):
    out = asyncio.run(ri.install_runtime("uv"))
    assert espia == []
    assert out["ok"] is False and out["needs_confirmation"] is True
    assert out["command"] and "uv" in out["command"]


def test_comando_distinto_del_propuesto_no_se_ejecuta(espia):
    out = asyncio.run(ri.install_runtime("uv", confirm_command="rm -rf ~"))
    assert espia == []
    assert out["needs_confirmation"] is True


def test_con_el_comando_exacto_se_ejecuta_ese_argv(espia, monkeypatch):
    propuesta = ri.proposed_install("uv")
    estado = {"uvx": False}
    monkeypatch.setattr(ri, "which", lambda t: "/x/uvx" if estado["uvx"] and t == "uvx" else None)

    async def run_y_instala(cmd, timeout=240.0):
        espia.append(list(cmd))
        estado["uvx"] = True
        return True, "ok"

    monkeypatch.setattr(ri, "_run", run_y_instala)
    out = asyncio.run(ri.install_runtime("uv", confirm_command=propuesta["display"]))
    assert espia == [propuesta["argv"]]
    assert out["ok"] is True


def test_endpoint_sin_confirmar_solo_propone(tmp_path, monkeypatch, espia):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    with TestClient(create_app()) as c:
        r = c.post("/api/mcp/install-runtime/uv")
        assert r.status_code == 200
        body = r.json()
        assert espia == []
        assert body["installed"] is False and body["needs_confirmation"] is True
        assert body["proposed_command"]


def test_endpoint_con_comando_exacto_ejecuta(tmp_path, monkeypatch, espia):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    propuesta = ri.proposed_install("uv")
    with TestClient(create_app()) as c:
        r = c.post("/api/mcp/install-runtime/uv", json={"command": propuesta["display"]})
        assert r.status_code == 200
        assert espia == [propuesta["argv"]]


def test_activar_conector_no_instala_a_escondidas(tmp_path, monkeypatch, espia):
    """Activar 'git' (uvx) con uv ausente NO debe lanzar ninguna instalación."""
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    with TestClient(create_app()) as c:
        r = c.put("/api/mcp/servers/git", json={"enabled": True})
        body = r.json()
        assert espia == []
        assert body["connected"] is False
        assert body.get("needs_runtime") == "uv"
        assert body.get("proposed_command")
        c.put("/api/mcp/servers/git", json={"enabled": False})
