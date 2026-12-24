"""F45 — Alcance de credenciales: cada conector MCP solo ve lo que necesita."""
import asyncio
import os
import sys

import pytest

from app.mcp import secrets_store


@pytest.fixture(autouse=True)
def _almacen(tmp_path, monkeypatch):
    for k in ("NOTION_API_KEY", "FIGMA_API_KEY", "BRAVE_API_KEY", "OTRA_CLAVE"):
        monkeypatch.delenv(k, raising=False)
    secrets_store.init(tmp_path)
    yield
    secrets_store._path = None


def test_las_claves_guardadas_no_viven_en_os_environ(tmp_path):
    secrets_store.set_key("NOTION_API_KEY", "secreto-notion")
    assert "NOTION_API_KEY" not in os.environ
    assert secrets_store.get("NOTION_API_KEY") == "secreto-notion"
    assert secrets_store.has_key("NOTION_API_KEY")


def test_init_no_vuelca_claves_al_entorno(tmp_path):
    secrets_store.set_key("FIGMA_API_KEY", "secreto-figma")
    secrets_store.init(tmp_path)           # simula reinicio
    assert "FIGMA_API_KEY" not in os.environ
    assert secrets_store.get("FIGMA_API_KEY") == "secreto-figma"


def test_la_clave_guardada_tiene_prioridad(monkeypatch):
    """SEC-03 (v10): almacén primero, entorno después (antes ganaba la exportada)."""
    secrets_store.set_key("BRAVE_API_KEY", "guardada")
    monkeypatch.setenv("BRAVE_API_KEY", "exportada")
    assert secrets_store.get("BRAVE_API_KEY") == "guardada"


def test_borrar_clave(tmp_path):
    secrets_store.set_key("OTRA_CLAVE", "x")
    assert secrets_store.delete_key("OTRA_CLAVE") is True
    assert secrets_store.get("OTRA_CLAVE") is None


def test_build_child_env_es_minimo(monkeypatch):
    from app.mcp.protocol import build_child_env
    monkeypatch.setenv("NOTION_API_KEY", "no-debe-pasar")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "tampoco")
    monkeypatch.setenv("GITHUB_TOKEN", "tampoco2")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy:3128")
    monkeypatch.setenv("LANG", "es_ES.UTF-8")
    env = build_child_env({"FIGMA_API_KEY": "si-debe-pasar"})
    assert env["FIGMA_API_KEY"] == "si-debe-pasar"
    assert env["HTTPS_PROXY"] == "http://proxy:3128"
    assert env["LANG"] == "es_ES.UTF-8"
    assert "PATH" in env
    for prohibida in ("NOTION_API_KEY", "AWS_SECRET_ACCESS_KEY", "GITHUB_TOKEN"):
        assert prohibida not in env, f"{prohibida} se filtró al conector"


def test_build_child_env_quita_variables_de_pyinstaller(monkeypatch):
    from app.mcp.protocol import build_child_env
    monkeypatch.setenv("_MEIPASS2", "/tmp/x")
    monkeypatch.setenv("PYTHONHOME", "/tmp/py")
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/lib")
    env = build_child_env({})
    assert not {"_MEIPASS2", "PYTHONHOME", "LD_LIBRARY_PATH"} & set(env)


@pytest.mark.asyncio
async def test_connect_no_ve_la_clave_de_otro_conector(monkeypatch):
    """Un conector arrancado en test NO ve la variable de otro conector."""
    from app.mcp import protocol
    from app.mcp.manager import MCPManager
    secrets_store.set_key("NOTION_API_KEY", "clave-de-notion")
    secrets_store.set_key("FIGMA_API_KEY", "clave-de-figma")

    capturado = {}

    class _Fake:
        stdin = stdout = stderr = None
        returncode = None

    async def fake_exec(*cmd, **kw):
        capturado["env"] = kw["env"]
        capturado["cmd"] = cmd
        return _Fake()

    async def sin_handshake(self, *a, **k):
        return None                          # el handshake falla: no importa aquí

    monkeypatch.setattr(protocol.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(protocol.MCPStdioClient, "_request", sin_handshake)
    monkeypatch.setattr("shutil.which", lambda c, path=None: "/usr/bin/" + c)

    mgr = MCPManager.__new__(MCPManager)
    mgr._clients, mgr._last_errors = {}, {}
    cfg = {"command": ["npx", "-y", "figma-developer-mcp@1.0.0", "--stdio"],
           "requires_key": ["FIGMA_API_KEY"],
           "env": {"FIGMA_API_KEY": "${FIGMA_API_KEY}"}}
    try:
        await mgr._connect_server("figma", cfg)
    except Exception:
        pass
    env = capturado["env"]
    assert env.get("FIGMA_API_KEY") == "clave-de-figma"
    assert "NOTION_API_KEY" not in env


def test_en_windows_los_servidores_python_escriben_en_utf8(monkeypatch):
    """Sin esto, un servidor con acentos en sus descripciones conectaba pero salía sin herramientas."""
    from types import SimpleNamespace

    import app.mcp.protocol as pr
    monkeypatch.setitem(sys.modules, "os", SimpleNamespace(name="nt", environ={}, path=os.path, getenv=os.getenv))
    assert pr.build_child_env({}, source={"PATH": "x"})["PYTHONUTF8"] == "1"
