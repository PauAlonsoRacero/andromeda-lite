"""P33 · S29: stderr drenado (8 KB), peticiones del servidor contestadas con -32601, cierre del grupo de procesos."""
import asyncio
import os
import sys
import time
from pathlib import Path

import pytest

FIX = Path(__file__).parent / "fixtures" / "mcp_ruidoso.py"


def _vivo(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:                                            # zombi = ya terminado
        return Path(f"/proc/{pid}/stat").read_text(encoding="utf-8").split()[2] != "Z"
    except OSError:
        return True


@pytest.mark.skipif(sys.platform == "win32", reason="grupo de procesos POSIX")
def test_servidor_ruidoso_conecta_y_se_cierra_entero(tmp_path):
    from app.mcp.protocol import MCPStdioClient
    pidf = tmp_path / "hijo.pid"
    c = MCPStdioClient(server_id="ruidoso", command=[sys.executable, str(FIX), str(pidf)],
                       env={"PATH": os.environ.get("PATH", "")})

    async def flujo():
        ok = await asyncio.wait_for(c.connect(), timeout=20)
        await asyncio.sleep(0.3)
        cola = c.stderr_text()
        await c.disconnect()
        return ok, cola
    ok, cola = asyncio.run(flujo())
    assert ok is True, c.last_error
    assert 0 < len(cola.encode()) <= 8192 and "ruido" in cola
    hijo = int(pidf.read_text())
    for _ in range(30):
        if not _vivo(hijo):
            break
        time.sleep(0.1)
    assert not _vivo(hijo), "el hijo del servidor sigue vivo tras desconectar"
