"""CORE-03 (Plan Maestro v10): estado deseado y real de los conectores MCP, por separado."""
import asyncio

import pytest

from app.mcp.manager import MCPManager


def _mg(monkeypatch, resultados):
    mg = MCPManager(config_path="config/mcp_servers.yaml")
    seq = list(resultados)

    async def _impl(sid):
        r = seq.pop(0) if seq else {"connected": False, "error_key": "mcp.err.connect_failed"}
        return dict(r)
    monkeypatch.setattr(mg, "_connect_one", _impl)
    return mg


def test_estados_posibles(monkeypatch):
    mg = _mg(monkeypatch, [{"connected": False, "needs_key": ["X"]}, {"connected": False, "needs_runtime": "node"},
                           {"connected": False, "error_key": "mcp.err.connect_failed"}])
    assert mg.status_of("a", False)["status"] == "desactivado"
    assert mg.status_of("a", True)["status"] == "conectando"             # deseado y aún sin resultado
    asyncio.run(mg.connect_one("a"))
    assert mg.status_of("a", True)["status"] == "requiere_clave"
    asyncio.run(mg.connect_one("a"))
    assert mg.status_of("a", True) == {"status": "requiere_runtime", "reason_key": "mcp.err.needs_node",
                                       "needs_key": [], "needs_runtime": "node"}
    asyncio.run(mg.connect_one("a"))
    assert mg.status_of("a", True)["status"] == "error"
    assert set(MCPManager.STATUSES) == {"desactivado", "conectando", "conectado", "requiere_clave", "requiere_runtime", "error"}


def test_reintento_con_retroceso_acotado(monkeypatch):
    mg = _mg(monkeypatch, [{"connected": False}, {"connected": False}, {"connected": False}, {"connected": True}])
    esperas = []

    async def _sleep(s):
        esperas.append(s)
    r = asyncio.run(mg.reconnect_with_backoff("a", attempts=3, base_s=2.0, sleep=_sleep))
    assert r["connected"] is False and r["attempts"] == 3 and esperas == [2.0, 4.0]      # nunca infinito


def test_sin_clave_no_se_reintenta(monkeypatch):
    mg = _mg(monkeypatch, [{"connected": False, "needs_key": ["K"]}])
    esperas = []

    async def _sleep(s):
        esperas.append(s)
    r = asyncio.run(mg.reconnect_with_backoff("a", sleep=_sleep))
    assert r["attempts"] == 1 and esperas == []


def test_error_interno_no_llega_a_la_respuesta(monkeypatch):
    mg = MCPManager(config_path="config/mcp_servers.yaml")
    monkeypatch.setattr(mg, "_load_config", lambda: {"servers": {"x": {"command": ["/bin/true"]}}})

    from pathlib import Path
    casa = str(Path.home())

    async def _boom(sid, cfg):
        raise RuntimeError(f"fallo en {casa}/secreto/ruta.py línea 12")
    monkeypatch.setattr(mg, "_connect_server", _boom)
    r = asyncio.run(mg.connect_one("x"))
    assert r["error_key"] == "mcp.err.connect_failed" and casa not in r["error"] and "secreto" not in r["error"]
    assert casa not in mg.last_error("x") and "RuntimeError" in mg.last_error("x")      # detalle saneado
    assert mg.status_of("x", True)["status"] == "error"


@pytest.mark.asyncio
async def test_reconectar_solo_si_esta_deseado(app_client, tmp_path, monkeypatch):
    from app.mcp import state
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    r = await app_client.post("/api/mcp/servers/git/reconnect")
    assert r.status_code in (409, 503)
    if r.status_code == 409:
        assert r.json()["status"] == "desactivado"
    state.set_enabled("git", True)
    mg = getattr(app_client._transport.app.state, "mcp_manager", None) if hasattr(app_client, "_transport") else None
    if mg is not None:
        async def _r(sid, **k):
            return {"connected": False, "needs_key": ["Z"], "attempts": 1}
        monkeypatch.setattr(mg, "reconnect_with_backoff", _r)
        mg._status["git"] = {"status": "requiere_clave", "reason_key": "mcp.st.needs_key", "at": 0, "needs_key": ["Z"],
                             "needs_runtime": None}
        d = (await app_client.post("/api/mcp/servers/git/reconnect")).json()
        assert d["desired"] is True and d["status"] == "requiere_clave"
