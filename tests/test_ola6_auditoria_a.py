"""Ola 6 · auditoría A (4-dic): un test por arreglo. Ver docs/audits/AUDITORIA-4dic-r2-a.md."""
import asyncio
import socket
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

_SERVER = r'''
import sys, json
BIG = int(sys.argv[1])
for line in sys.stdin:
    m = json.loads(line)
    if "id" not in m:
        continue
    meth = m["method"]
    if meth == "initialize":
        r = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "x", "version": "1"}}
    elif meth == "tools/list":
        r = {"tools": [{"name": "big", "description": "d", "inputSchema": {"type": "object"}}]}
    elif meth == "tools/call":
        r = {"content": [{"type": "text", "text": "A" * BIG}]}
    else:
        print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "error": {"code": -32601, "message": "no"}}), flush=True)
        continue
    print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": r}), flush=True)
'''


# 1 · MCP: una respuesta de más de 64 KiB (límite por defecto de asyncio) se descartaba entera
def test_mcp_respuesta_grande_no_se_pierde(tmp_path):
    from app.mcp.protocol import MCPStdioClient
    srv = tmp_path / "srv.py"
    srv.write_text(_SERVER)

    async def go(n):
        c = MCPStdioClient("big", [sys.executable, str(srv), str(n)])
        try:
            assert await c.connect()
            return await c.call_tool("big", {})
        finally:
            await c.disconnect()
    r = asyncio.run(go(300_000))
    assert not r.is_error and len(r.text) == 300_000


def test_mcp_linea_gigante_esta_acotada(tmp_path, monkeypatch):
    """Un servidor hostil no puede hacernos guardar una línea sin tope: se corta al llegar al límite y no cuelga."""
    from app.mcp import protocol
    monkeypatch.setattr(protocol, "STDOUT_LINE_LIMIT", 256 * 1024)
    srv = tmp_path / "srv.py"
    srv.write_text(_SERVER)

    async def go():
        c = protocol.MCPStdioClient("big", [sys.executable, str(srv), str(2_000_000)])
        try:
            assert await c.connect()
            return await c.call_tool("big", {})
        finally:
            await c.disconnect()
    assert asyncio.run(go()).is_error


# 2 · Rate limit: «/api/chat» no es prefijo de «/api/chats»
def test_ratelimit_chats_no_comparte_cubo_con_chat():
    from app.middleware import RateLimitMiddleware
    mw = RateLimitMiddleware(app=lambda *a: None)
    assert mw._get_path_key("/api/chats") == "default"
    assert mw._get_path_key("/api/chats/abc") == "default"
    assert mw._get_path_key("/api/chat") == "/api/chat"
    assert mw._get_path_key("/api/chat/stream") == "/api/chat"
    assert mw._get_path_key("/api/sandbox/run") == "/api/sandbox/run"
    assert mw._get_path_key("/api/visionary") == "default"


# 3 · X-Request-ID: solo caracteres seguros y corto
def test_request_id_se_sanea():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.middleware import RequestIDMiddleware
    app = FastAPI()
    app.add_middleware(RequestIDMiddleware)

    @app.get("/x")
    def x():
        return {}
    c = TestClient(app)
    assert c.get("/x", headers={"X-Request-ID": "abc-123.x_y"}).headers["X-Request-ID"] == "abc-123.x_y"
    for malo in ("a b", "x" * 65, "<script>", "a;b"):
        got = c.get("/x", headers={"X-Request-ID": malo}).headers["X-Request-ID"]
        assert got != malo and len(got) == 8


# 4 · egress_proxy: plazo total de la cabecera y tope de conexiones
def test_proxy_cabecera_lenta_se_corta(monkeypatch):
    from app.core import egress_proxy as ep
    monkeypatch.setattr(ep, "_HEAD_DEADLINE", 0.6)
    a, b = socket.socketpair()
    try:
        def goteo():
            for _ in range(10):
                try:
                    b.sendall(b"G")
                except OSError:
                    return
                time.sleep(0.25)
        import threading
        threading.Thread(target=goteo, daemon=True).start()
        t0 = time.monotonic()
        assert ep._read_head(a) is None          # sin el plazo total, cada byte reiniciaba el temporizador
        assert time.monotonic() - t0 < 2.0
    finally:
        a.close()
        b.close()


def test_proxy_tope_de_conexiones(monkeypatch):
    from app.core import egress_proxy as ep
    monkeypatch.setattr(ep, "MAX_CONNECTIONS", 1)
    px = ep.EgressProxy(["allowed.test"]).start_tcp()
    try:
        c1 = socket.create_connection(("127.0.0.1", px.port))          # ocupa la única plaza (no manda cabecera)
        time.sleep(0.2)
        c2 = socket.create_connection(("127.0.0.1", px.port))
        c2.settimeout(3)
        assert b" 503 " in c2.recv(200)
        assert any(d["reason"] == "demasiadas_conexiones" for d in px.decisions())
        c1.close()
        c2.close()
        time.sleep(0.3)
        c3 = socket.create_connection(("127.0.0.1", px.port))          # liberada: vuelve a haber plaza
        c3.sendall(b"GET http://evil.test/ HTTP/1.1\r\n\r\n")
        c3.settimeout(3)
        assert b" 403 " in c3.recv(200)
        c3.close()
    finally:
        px.stop()


# 5 · egress_bridge: ficheros de seguridad de la carpeta de datos
@pytest.mark.parametrize("nombre", ["hooks.json", "security.json", "policy.yaml", "trust.json", "isolation_profiles.json",
                                    "mcp_imported.json", "mcp_secrets.json", "Hooks.JSON"])
def test_bridge_protege_ficheros_de_seguridad_de_datos(tmp_path, nombre):
    from app.core.egress_bridge import EgressBridge
    b = EgressBridge(tmp_path)
    assert b.protected_reason(tmp_path / nombre)
    d = b.evaluate(tmp_path / nombre, b"{}")
    assert d.action == "ask" and "autoproteccion" in d.kinds
    assert b.protected_reason(tmp_path / "projects" / "p" / nombre) is None      # dentro de un proyecto no aplica


# 6 · bwrap: proyecto = carpeta personal → lo sensible se tapa
def test_bwrap_tapa_rutas_sensibles_si_el_proyecto_contiene_home(tmp_path, monkeypatch):
    from app.agent import sandbox
    casa = tmp_path / "casa"
    (casa / ".ssh").mkdir(parents=True)
    (casa / ".netrc").write_text("machine x password y")
    (casa / "proyecto").mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: casa))
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    (tmp_path / "datos").mkdir()
    a = sandbox._bwrap_args(casa, False)
    assert ["--tmpfs", str(casa.resolve() / ".ssh")] == a[a.index(str(casa.resolve() / ".ssh")) - 1:][:2]
    i = a.index(str(casa.resolve() / ".netrc"))
    assert a[i - 2:i + 1] == ["--ro-bind", "/dev/null", str(casa.resolve() / ".netrc")]
    # un proyecto normal dentro de HOME no lleva máscaras
    assert "--tmpfs" not in sandbox._bwrap_args(casa / "proyecto", False)[sandbox._bwrap_args(casa / "proyecto", False).index("--bind"):]
    # un proyecto que vive DENTRO de una ruta sensible se RECHAZA (AME-028), no se exceptúa
    (casa / ".ssh" / "p").mkdir()
    with pytest.raises(sandbox.SandboxRootRefused):
        sandbox._bwrap_masks([str(casa / ".ssh" / "p")])


# 7 · claves guardadas: el valor recién guardado queda «vivo» para credentials.scrub
def test_set_key_registra_valor_vivo(tmp_path, monkeypatch):
    from app.core import credentials
    from app.mcp import secrets_store as ss
    monkeypatch.setattr(credentials, "_LIVE", set())
    monkeypatch.setattr(ss, "_kr", None)
    monkeypatch.setattr(ss, "_path", tmp_path / "mcp_secrets.json")
    ss.set_key("MI_CLAVE_X", "valor-muy-secreto-123")
    assert "valor-muy-secreto-123" not in credentials.scrub("error: valor-muy-secreto-123 en la cabecera")


def test_brave_resuelve_la_clave_con_resolve_secret(monkeypatch):
    from app.core import web_search
    from app.mcp import secrets_store as ss
    monkeypatch.setattr(ss, "get", lambda k: None)                       # si usara get() diría «falta la clave»
    monkeypatch.setattr(ss, "resolve_secret", lambda k: "clave-brave-123")

    def parar(*a, **k):
        raise RuntimeError("llegó a la red")
    monkeypatch.setattr(web_search, "guarded_client", parar)
    with pytest.raises(RuntimeError, match="llegó a la red"):
        asyncio.run(web_search._search_brave("q", 3, 5.0))
