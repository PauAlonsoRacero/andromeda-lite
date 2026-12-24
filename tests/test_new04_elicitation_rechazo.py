"""NEW-04 → AND-104 (ADR-008 sustituido el 3 dic 2026): sin interfaz de formulario, Andromeda NO acepta datos del usuario por una petición del servidor."""
import asyncio
import json
import sys
from pathlib import Path

from app.mcp.protocol import MCPStdioClient

ROOT = Path(__file__).resolve().parents[1]
FAKE = str(Path(__file__).parent / "fixtures" / "fake_mcp_tasks_server.py")


def test_peticion_del_servidor_en_mitad_de_una_llamada_se_rechaza_sin_colgarse(tmp_path):
    estado = tmp_path / "s.json"

    async def go():
        c = MCPStdioClient("srv", [sys.executable, FAKE, "pregunta", str(estado)])
        assert await c.connect()
        try:
            r = await asyncio.wait_for(c.call_tool("rapido", {}), 5)
            assert r.text == "sin datos del usuario"
        finally:
            await c.disconnect()
    asyncio.run(go())
    s = json.loads(estado.read_text())
    assert s["calls"] == 1                                              # no se repitió la llamada
    rep = s["client_replies"]
    assert len(rep) == 1 and rep[0]["error"]["code"] in (-32601, -32602) and "result" not in rep[0]   # nada de datos ni «aceptar»


def test_el_cliente_no_anuncia_capacidad_de_preguntar():
    src = (ROOT / "backend/app/mcp/protocol.py").read_text()
    assert "ELICITATION.client_capabilities()" in src          # AND-104: la capacidad solo se declara si hay interfaz
    from app.mcp.elicitation import ELICITATION
    assert "elicitation" not in ELICITATION.client_capabilities()   # sin gancho de interfaz: no se anuncia


def test_adr_008_documenta_la_decision_y_el_criterio_de_reapertura():
    adr = (ROOT / "docs/adr/ADR-008-elicitation-mcp-a44.md").read_text()
    for frag in ("A44", "Estado: sustituido por AND-104", "input_required", "Qué medir", "contraseñas"):
        assert frag in adr
