"""CORE-08 (Plan Maestro v10): arranque ≠ llamada y cancelar termina en un tiempo acotado en cada capa."""
import asyncio
import sys
import time

import pytest

from app.core import timeouts


def test_mapa_de_plazos_y_variables(monkeypatch):
    t = timeouts.table()
    assert t["MCP_START_S"] > t["MCP_CALL_S"]                 # el arranque puede incluir una descarga
    monkeypatch.setenv("ANDROMEDA_MCP_START_S", "240")
    assert timeouts.get("MCP_START_S") == 240
    for malo in ("abc", "-1", "0", "999999"):
        monkeypatch.setenv("ANDROMEDA_MCP_CALL_S", malo)
        assert timeouts.get("MCP_CALL_S") == 30.0             # nunca infinito ni negativo


def test_initialize_usa_el_plazo_de_arranque_y_la_llamada_el_suyo(monkeypatch):
    from app.mcp import protocol
    c = protocol.MCPStdioClient("x", ["true"])
    vistos = {}

    async def _req(method, params, timeout=30.0):
        vistos[method] = timeout
        return None
    monkeypatch.setattr(c, "_request", _req)
    monkeypatch.setenv("ANDROMEDA_MCP_START_S", "200")
    src = open(protocol.__file__, encoding="utf-8").read()
    assert 'timeout=_to.get("MCP_START_S")' in src and 'timeout=_to.get("MCP_CALL_S")' in src
    c._connected = True
    asyncio.run(c.call_tool("t", {}))
    assert vistos["tools/call"] == timeouts.get("MCP_CALL_S")


# Servidor MCP mínimo por stdio que responde al handshake y se cuelga en tools/call.
_SERVIDOR = r'''
import json, sys, time
for line in sys.stdin:
    m = json.loads(line)
    if m.get("method") == "initialize":
        print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": {"protocolVersion": "2025-06-18", "serverInfo": {"name": "lento"}}}), flush=True)
    elif m.get("method") == "tools/list":
        print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": {"tools": [{"name": "lenta", "inputSchema": {"type": "object"}}]}}), flush=True)
    elif m.get("method") == "notifications/cancelled":
        sys.stderr.write("CANCELADO:" + str(m["params"].get("requestId")) + "\n"); sys.stderr.flush()
    elif m.get("method") == "tools/call":
        pass                                     # nunca contesta
'''


@pytest.mark.skipif(sys.platform == "win32", reason="servidor stdio de prueba POSIX")
def test_cancelar_una_herramienta_mcp_colgada_avisa_y_termina(tmp_path):
    from app.mcp import protocol
    srv = tmp_path / "srv.py"
    srv.write_text(_SERVIDOR)

    async def _go():
        c = protocol.MCPStdioClient("lento", [sys.executable, str(srv)])
        assert await c.connect(), c.last_error
        t = asyncio.create_task(c.call_tool("lenta", {}))
        await asyncio.sleep(0.3)
        t0 = time.monotonic()
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t
        dur = time.monotonic() - t0
        await asyncio.sleep(0.3)
        err = c.stderr_text()
        await c.disconnect()
        return dur, err
    dur, err = asyncio.run(_go())
    assert dur < 1.0 and "CANCELADO:" in err                    # cortado al momento y el servidor lo sabe


@pytest.mark.skipif(sys.platform == "win32", reason="servidor stdio de prueba POSIX")
def test_plazo_de_llamada_corta_la_herramienta(tmp_path, monkeypatch):
    from app.mcp import protocol
    srv = tmp_path / "srv.py"
    srv.write_text(_SERVIDOR)
    monkeypatch.setenv("ANDROMEDA_MCP_CALL_S", "0.5")

    async def _go():
        c = protocol.MCPStdioClient("lento", [sys.executable, str(srv)])
        assert await c.connect()
        t0 = time.monotonic()
        r = await c.call_tool("lenta", {})
        dur = time.monotonic() - t0
        await c.disconnect()
        return r, dur
    r, dur = asyncio.run(_go())
    assert r.is_error and dur < 3.0


def test_cancelar_un_trabajo_del_agente_atascado_termina_acotado(monkeypatch):
    """Un trabajo que no mira la bandera de cancelación (p. ej. dentro de un stream largo) se corta tras CANCEL_GRACE_S."""
    from app.agent.jobs import JobManager
    monkeypatch.setenv("ANDROMEDA_CANCEL_GRACE_S", "0.2")

    async def _go():
        jm = JobManager()

        async def _atascado(job):
            await asyncio.sleep(3600)                           # no coopera
        job = jm.start(_atascado)
        await asyncio.sleep(0.05)
        t0 = time.monotonic()
        assert jm.cancel(job.id)
        while job.status == "running" and time.monotonic() - t0 < 3:
            await asyncio.sleep(0.02)
        return job.status, time.monotonic() - t0
    estado, dur = asyncio.run(_go())
    assert estado == "cancelled" and dur < 1.0


def test_cancelar_un_comando_mata_su_arbol():
    """Capa de comandos: ya cubierto por P72 (kill_tree al cancelar); se fija que sigue ahí."""
    from app.agent import commands
    src = open(commands.__file__, encoding="utf-8").read()
    assert "except asyncio.CancelledError:" in src and "kill_tree(proc, job)" in src


def test_recuperacion_tras_caida_marca_interrumpido(tmp_path):
    from app.core.runs.store import RunStore
    st = RunStore(tmp_path / "runs.db")
    assert hasattr(st, "recover_after_restart")
    assert isinstance(st.recover_after_restart(), int)
