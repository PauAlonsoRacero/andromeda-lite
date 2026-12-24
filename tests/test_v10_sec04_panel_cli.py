"""SEC-04 pasos 4-5: el panel CLI dice, por perfil, si tiene red y qué credenciales lee; en Windows se deshabilita sin fingir."""
import pytest


@pytest.mark.asyncio
async def test_cada_perfil_declara_red_y_credenciales(app_client):
    d = (await app_client.get("/api/mcp/cli")).json()
    assert d["profiles"]
    for p in d["profiles"]:
        assert isinstance(p["network"], bool) and isinstance(p["creds"], list) and isinstance(p["readonly"], bool)
    gh = next(p for p in d["profiles"] if p["id"] == "gh")
    assert gh["creds"] == [".config/gh"]


@pytest.mark.asyncio
async def test_windows_deshabilitado_y_explicado(app_client, monkeypatch):
    from app.mcp import cli_runner
    monkeypatch.setattr(cli_runner, "kind", lambda: "none")
    from app.routes import mcp as rm
    monkeypatch.setattr(rm, "_plataforma", lambda: "win32")
    d = (await app_client.get("/api/mcp/cli")).json()
    assert d["execution"] == "disabled" and "Windows" in d["note"] and "no se finge" in d["note"]


def test_carpetas_de_claude_y_code_protegidas():
    from app.core import sensitive_paths as sp
    for r in ("Library/Application Support/Claude", "Library/Application Support/Code", ".config/Code", "AppData/Roaming/Claude"):
        assert r in sp.SENSITIVE_HOME
