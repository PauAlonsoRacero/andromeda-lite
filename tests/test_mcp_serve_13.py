"""Servidor MCP de Andromeda: solo lectura, `readOnlyHint` en todo, sin memorias sensibles por defecto, stdio limpio."""
import importlib.util
import io
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _cli():
    spec = importlib.util.spec_from_file_location("andromeda_cli_mcp", ROOT / "cli" / "andromeda_cli.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


cli = _cli()


def _call(name, args=None, **kw):
    return cli.mcp_handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args or {}}}, "http://b", **kw)


def test_todas_las_herramientas_son_de_solo_lectura():
    assert cli.MCP_TOOLS
    for t in cli.MCP_TOOLS:
        a = t["annotations"]
        assert a["readOnlyHint"] is True and a["destructiveHint"] is False and a["openWorldHint"] is False, t["name"]
        assert t["inputSchema"]["additionalProperties"] is False
    nombres = " ".join(t["name"] for t in cli.MCP_TOOLS)
    assert not any(v in nombres for v in ("write", "delete", "save", "run", "exec", "remove", "update"))


def test_initialize_negocia_version_y_notificacion_no_responde():
    r = cli.mcp_handle({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}}, "x")
    assert r["result"]["protocolVersion"] == "2025-03-26" and "tools" in r["result"]["capabilities"]
    r = cli.mcp_handle({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"protocolVersion": "2099-01-01"}}, "x")
    assert r["result"]["protocolVersion"] == cli.MCP_PROTOCOLS[0]
    assert cli.mcp_handle({"jsonrpc": "2.0", "method": "notifications/initialized"}, "x") is None


def test_metodo_y_herramienta_desconocidos():
    assert cli.mcp_handle({"jsonrpc": "2.0", "id": 1, "method": "resources/list"}, "x")["error"]["code"] == -32601
    assert _call("andromeda_borrar_todo")["error"]["code"] == -32602


def test_memoria_excluye_sensibles_por_defecto():
    vistos = []
    get = lambda url, t=15: vistos.append(url) or {"results": []}      # noqa: E731
    _call("andromeda_search_memory", {"query": "gustos"}, get=get)
    _call("andromeda_search_memory", {"query": "gustos"}, sensible=True, get=get)
    assert "exclude_sensitive=true" in vistos[0] and "exclude_sensitive" not in vistos[1]


def test_argumentos_invalidos_son_error_de_herramienta_no_de_protocolo():
    for n, a in (("andromeda_get_conversation", {"id": "../../etc/passwd"}), ("andromeda_search_memory", {"query": " "}),
                 ("andromeda_read_file", {})):
        r = _call(n, a, get=lambda *x: {"ok": 1})
        assert r["result"]["isError"] is True


def test_backend_caido_y_recorte():
    r = _call("andromeda_status", get=lambda *a: {"error": "refused"})
    assert r["result"]["isError"] and "no respondió" in r["result"]["content"][0]["text"]
    r = _call("andromeda_list_files", get=lambda *a: {"files": ["x" * 300_000]})
    assert len(r["result"]["content"][0]["text"]) < 100_100 and "recortado" in r["result"]["content"][0]["text"]


def test_bucle_stdio_json_roto_y_solo_protocolo_en_stdout():
    entrada = io.StringIO('no es json\n{"jsonrpc":"2.0","id":1,"method":"tools/list"}\n\n{"jsonrpc":"2.0","method":"notifications/initialized"}\n[1]\n')
    salida = io.StringIO()
    assert cli.cmd_mcp_serve([], stdin=entrada, stdout=salida) == 0
    lineas = [json.loads(x) for x in salida.getvalue().splitlines()]
    assert lineas[0]["error"]["code"] == -32700 and len(lineas[1]["result"]["tools"]) == len(cli.MCP_TOOLS) and lineas[2]["error"]["code"] == -32700
    assert len(lineas) == 3


def test_proceso_real_por_stdio():
    msgs = '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18"}}\n{"jsonrpc":"2.0","id":2,"method":"ping"}\n'
    r = subprocess.run([sys.executable, str(ROOT / "cli" / "andromeda_cli.py"), "mcp-serve"], input=msgs, capture_output=True,    # noqa: S603
                       text=True, timeout=30, env={**os.environ, "ANDROMEDA_URL": "http://127.0.0.1:9"})
    assert r.returncode == 0
    out = [json.loads(x) for x in r.stdout.splitlines()]
    assert out[0]["result"]["serverInfo"]["name"] == "andromeda" and out[1]["result"] == {}


# ── el backend filtra de verdad ──
def test_backend_filtra_memorias_sensibles(tmp_path, monkeypatch):
    from tests.test_desktop_path import _client

    class Mem:
        async def search(self, q, k=5):
            return [{"content": "Prefiere respuestas cortas"}, {"content": "Tengo diabetes tipo 2 y me inyecto insulina"}]

        async def list_all(self, limit=200):
            return await self.search("", 5)

    c = _client(tmp_path, monkeypatch)
    with c:
        c.app.state.memory_store = Mem()
        h = {"X-Andromeda-Token": c.app.state.session_token}
        todo = c.get("/api/memory/search?q=x", headers=h).json()["results"]
        limpio = c.get("/api/memory/search?q=x&exclude_sensitive=true", headers=h).json()["results"]
        assert len(todo) == 2 and [r["content"] for r in limpio] == ["Prefiere respuestas cortas"]
        assert len(c.get("/api/memory/list?exclude_sensitive=true", headers=h).json()["memories"]) == 1
