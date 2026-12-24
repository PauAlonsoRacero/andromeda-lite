"""18.2 — el origen de un dato guardado tras leer contenido externo (web/MCP/archivo) se conserva al aprobarlo."""
from app.agent.memory_tools import origin_from_taint
from app.memory.pending import PendingStore


def test_origen_segun_fuente():
    assert origin_from_taint({"web"}) == "web"
    assert origin_from_taint({"documents", "mcp"}) == "mcp"
    assert origin_from_taint({"documents"}) == "file"
    assert origin_from_taint(None) == "ai"


def test_pendiente_guarda_origen(tmp_path):
    ps = PendingStore(tmp_path)
    it = ps.add("temas/gustos", "le gusta el té", "web", origin="web")
    assert ps.take(it["id"])["origin"] == "web"
    assert ps.add("temas/x", "y", "z")["origin"] == "ai"
