"""AND-31 · modo offline comprobable: tarea local de extremo a extremo con los sockets bloqueados (fixture `sin_red`), cierre de egress
en TRANSPORTE (sin llegar al socket), traza sin salidas permitidas y diagnóstico unificado de funciones no disponibles."""
import asyncio
import socket

import httpx
import pytest

from app.agent.loop import AgentLoop, ModelReply
from app.agent.tools import Tool, ToolContext, default_registry
from app.core import netpolicy, offline_diag
from app.core.netpolicy import OfflineError, guarded_sync_client
from app.core.workspace import Workspace


@pytest.fixture
def offline():
    p = netpolicy.policy
    estado = (p._forced_offline, getattr(p, "_allow", None))
    p.set_allowlist(None)
    p.set_offline(True)
    p.clear()
    yield p
    p.set_offline(estado[0])
    p.set_allowlist(estado[1])
    p.clear()


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    w = Workspace(root=root.resolve())
    w.checkpoint = w.versions.begin("c", "turno", "agente")
    return w


def call(name, **a):
    return {"name": name, "arguments": a}


def guion(*replies):
    it = iter(replies)

    async def chat(messages, opts):
        return next(it)
    return chat


# ── el propio fixture corta la red (si no, el resto de pruebas no demostraría nada) ───────────────
def test_la_fixture_corta_lo_externo_y_deja_el_loopback(sin_red):
    with pytest.raises(OSError):
        socket.create_connection(("203.0.113.7", 80), timeout=1)
    with pytest.raises(socket.gaierror):
        socket.getaddrinfo("ejemplo.invalid", 80)
    with pytest.raises(httpx.HTTPError):
        httpx.Client(trust_env=False, timeout=1).get("http://ejemplo.invalid/")   # cliente SIN guardia: solo el socket lo detiene
    assert sin_red and any(x.startswith("getaddrinfo:ejemplo.invalid") or x.startswith("create_connection:") for x in sin_red)
    sin_red.clear()
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0)); srv.listen(1)
    c = socket.create_connection(srv.getsockname(), timeout=1)   # loopback permitido
    c.close(); srv.close()
    assert sin_red == []


# ── cierre en transporte ──────────────────────────────────────────────────────────────────────────
def test_el_transporte_cierra_antes_del_socket(sin_red, offline):
    with guarded_sync_client("prueba") as cli:                    # transporte REAL de httpx, sin MockTransport
        with pytest.raises(OfflineError, match="Sin red"):
            cli.get("http://ejemplo.invalid/x")
    assert sin_red == []                                          # ni siquiera se intentó resolver/conectar
    assert offline.log()[0]["allowed"] is False


def test_el_cierre_cubre_loopback_en_modo_sin_red(sin_red, offline):
    with guarded_sync_client("prueba") as cli, pytest.raises(OfflineError):
        cli.get("http://127.0.0.1:9/x")
    assert sin_red == []


# ── tarea local de extremo a extremo con la red cortada ───────────────────────────────────────────
def test_tarea_local_con_red_cortada(sin_red, offline, ws):
    def intenta_salir(ctx, a):
        try:
            with guarded_sync_client("herramienta") as cli:
                return cli.get("https://ejemplo.invalid/datos").text
        except OfflineError as exc:
            return f"sin red: {exc}"
    reg = default_registry()
    reg.register(Tool("intenta_salir", "intenta una petición externa", {"type": "object", "properties": {}}, intenta_salir,
                      read_only=True, category="web", external=True))
    chat = guion(ModelReply("", [call("write_file", path="notas.txt", content="hecho en local")]),
                 ModelReply("", [call("intenta_salir")]), ModelReply("terminado", []))
    r = asyncio.run(AgentLoop(reg, chat, ToolContext(ws), tool_mode="native", mode="act").run([{"role": "user", "content": "x"}]))
    assert r.text == "terminado"
    assert (ws.root / "notas.txt").read_text() == "hecho en local"       # la tarea local se completó
    assert sin_red == []                                                  # ningún socket externo intentado
    traza = offline.log()
    assert traza and all(e["allowed"] is False for e in traza)            # la traza no contiene salidas permitidas
    assert {e["purpose"] for e in traza} == {"herramienta"}


@pytest.mark.asyncio
async def test_arranque_de_la_app_con_red_cortada(sin_red, offline, app_client):
    r = await app_client.get("/api/health")
    assert r.status_code in (200, 503)                              # 503 = Ollama ausente (honesto), nunca un intento de red
    assert sin_red == []


# ── diagnóstico unificado ─────────────────────────────────────────────────────────────────────────
def test_diagnostico_unificado(offline):
    with guarded_sync_client("búsqueda web") as cli, pytest.raises(OfflineError):
        cli.get("https://buscador.invalid/q")
    rep = offline_diag.report(offline)
    assert rep["offline"] is True and rep["still_works"]
    ids = {f["id"] for f in rep["unavailable"]}
    assert {"web_search", "fetch_url", "cloud_models", "updates"} <= ids
    assert all(f["reason"] and f["alternative"] for f in rep["unavailable"])
    assert {"purpose": "búsqueda web", "host": "buscador.invalid", "count": 1} in rep["blocked_attempts"]
    assert "https://" not in str(rep["blocked_attempts"])                   # solo propósito y host


def test_diagnostico_vacio_con_red(offline):
    offline.set_offline(False)
    rep = offline_diag.report(offline)
    assert rep["offline"] is False and rep["unavailable"] == []
