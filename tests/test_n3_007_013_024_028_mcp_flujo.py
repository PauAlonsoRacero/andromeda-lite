"""N3-007..013, N3-024, N3-028 — stream MCP incompleto, filtro <think>, errores, handshake fallido, carrera conectar/desactivar,
estado real, catálogo vacío/paginado, allowlist sin host y tipos estrictos."""
import asyncio
import itertools
import json
import os
import sys
import time
import types
from pathlib import Path

import pytest

import app.mcp.executor as mx
from app.core import permissions as perm
from app.mcp.protocol import MCPResult, MCPStdioClient, MCPTool

FIX = Path(__file__).parent / "fixtures" / "mcp_mudo.py"


def run(c):
    return asyncio.run(c)


# ── N3-008 ──────────────────────────────────────────────────────────────────
def _filtrar(trozos):
    f = mx.ThinkFilter()
    return "".join(f.feed(t) for t in trozos) + f.flush()


def test_think_todas_las_particiones_dan_lo_mismo():
    texto = "hola <think>razono</think>mundo <think>x</think>fin"
    for i, j in itertools.combinations(range(len(texto) + 1), 2):
        assert _filtrar([texto[:i], texto[i:j], texto[j:]]) == "hola mundo fin", (i, j)
    assert _filtrar(list(texto)) == "hola mundo fin"           # carácter a carácter


def test_think_token_con_texto_y_etiqueta_conserva_el_texto():
    assert _filtrar(["util<think>oculto", "</think>visible"]) == "utilvisible"
    assert _filtrar(["a<", "b>c"]) == "a<b>c"                  # un «<» que no abre etiqueta no se pierde al EOF
    assert _filtrar(["<thi"]) == "<thi"
    assert _filtrar(["a<think>sin cerrar"]) == "a"            # razonamiento sin cerrar no se muestra


# ── N3-007 ──────────────────────────────────────────────────────────────────
class _Resp:
    def __init__(self, lineas, falla=False):
        self.lineas, self.falla = lineas, falla

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    def raise_for_status(self):
        pass

    async def aiter_lines(self):
        for x in self.lineas:
            yield x
        if self.falla:
            raise RuntimeError("conexión cortada")


class _Cli:
    def __init__(self, lineas, falla=False):
        self.lineas, self.falla = lineas, falla

    def __call__(self, *a, **k):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    def stream(self, *a, **k):
        return _Resp(self.lineas, self.falla)


def _l(txt, done=False):
    return json.dumps({"message": {"content": txt}, "done": done})


def _stream(monkeypatch, lineas, falla=False):
    monkeypatch.setattr(mx.httpx, "AsyncClient", _Cli(lineas, falla))
    ejecutadas = []

    class Mgr:
        tools = [types.SimpleNamespace(name="get_time", description="hora", input_schema={}, server_id="x")]

        async def call_tool(self, n, a, *r):
            ejecutadas.append(n)
            return MCPResult(tool_name=n, server_id="x", content=[{"type": "text", "text": "14:05"}])

        def resolve(self, n, s=None):
            return None, n

    emitidos = []

    async def emit(t):
        emitidos.append(t)

    ex = mx.MCPExecutor(Mgr())
    texto, log = run(ex.stream_with_tools(prompt="hora", model_name="m", system_prompt="s", ollama_url="http://x", on_token=emit,
                                          max_tool_rounds=1))
    return ex, texto, log, ejecutadas, emitidos


LLAMADA = '<tool_call>{"tool": "get_time", "input": {}}</tool_call>'


def test_stream_sin_done_no_ejecuta_herramientas_aunque_la_llamada_este_completa(monkeypatch):
    ex, texto, log, ejecutadas, _ = _stream(monkeypatch, [_l(LLAMADA)])           # sin `done`
    assert ejecutadas == [] and log == [] and ex.stream_incompleto is True


def test_stream_con_json_roto_o_excepcion_no_ejecuta(monkeypatch):
    ex, *_r, ejecutadas, _ = _stream(monkeypatch, [_l(LLAMADA), "{no json", _l("", True)])
    assert ejecutadas == [] and ex.stream_incompleto
    ex, texto, log, ejecutadas, _ = _stream(monkeypatch, [_l("Hola "), _l(LLAMADA)], falla=True)
    assert ejecutadas == [] and ex.stream_incompleto and texto.startswith("Hola")


def test_stream_completo_si_ejecuta(monkeypatch):
    ex, texto, log, ejecutadas, _ = _stream(monkeypatch, [_l(LLAMADA), _l("", True)])
    assert ejecutadas == ["get_time"] and ex.stream_incompleto is False


def test_stream_think_partido_no_se_cuela(monkeypatch):
    _, texto, _, _, emitidos = _stream(monkeypatch, [_l("<th"), _l("ink>secreto</th"), _l("ink>visible"), _l("", True)])
    assert "secreto" not in "".join(emitidos) and "".join(emitidos) == "visible"


# ── N3-028 (executor) ───────────────────────────────────────────────────────
def test_extractor_exige_input_objeto_y_nombre_texto():
    ex = mx.MCPExecutor(types.SimpleNamespace(tools=[]))
    assert ex._extract_tool_calls('<tool_call>{"tool": "a", "input": [1]}</tool_call>') == []
    assert ex._extract_tool_calls('<tool_call>{"tool": 5, "input": {}}</tool_call>') == []
    assert ex._extract_tool_calls('<tool_call>[1]</tool_call>') == []
    assert ex._extract_tool_calls('<tool_call>{"tool": "a", "input": {"x": 1}}</tool_call>') == [{"name": "a", "input": {"x": 1}}]


def test_run_tool_calls_no_ejecuta_args_no_objeto():
    llamadas = []

    class Mgr:
        tools = []

        async def call_tool(self, n, a, *r):
            llamadas.append((n, a))

    ex = mx.MCPExecutor(Mgr())
    msgs, log = [], []
    run(ex._run_tool_calls([{"name": "write_file", "input": "no-objeto"}], msgs, "x", log))
    assert llamadas == [] and log[0]["blocked"] is True and log[0]["is_error"] is True


# ── N3-009 ──────────────────────────────────────────────────────────────────
def _cliente(respuesta):
    c = MCPStdioClient("s", ["x"])
    c._connected = True

    async def req(method, params, timeout=30.0):
        return respuesta
    c._request = req
    return c


def test_iserror_con_texto_llena_error_msg_saneado_y_acotado():
    canario = "ghp_" + "A1b2C3d4E5" * 4
    r = run(_cliente({"isError": True, "content": [{"type": "text", "text": f"fallo con {canario} " + "x" * 5000}]}).call_tool("t", {}))
    assert r.is_error and r.error_msg.startswith("El servidor devolvió un error:")
    assert canario not in r.error_msg and len(r.error_msg) < 1100


def test_iserror_sin_texto_da_mensaje_generico_y_ok_no_marca_error():
    r = run(_cliente({"isError": True, "content": []}).call_tool("t", {}))
    assert r.is_error and r.error_msg
    r = run(_cliente({"content": [{"type": "text", "text": "ok"}]}).call_tool("t", {}))
    assert not r.is_error and r.error_msg == ""
    r = run(_cliente({"isError": "false", "content": []}).call_tool("t", {}))     # solo `true` booleano es error
    assert not r.is_error


def test_executor_muestra_el_motivo_del_error_aunque_error_msg_este_vacio():
    class Mgr:
        tools = []

        async def call_tool(self, n, a, *r):
            return MCPResult(tool_name=n, server_id="builtin-fs", content=[{"type": "text", "text": "motivo-visible"}], is_error=True)

        def resolve(self, n, s=None):
            return "builtin-fs", n

    msgs = []
    run(mx.MCPExecutor(Mgr())._run_tool_calls([{"name": "read_file", "input": {"path": "a"}}], msgs, "x", []))
    assert "motivo-visible" in msgs[-1]["content"]


# ── N3-010 ──────────────────────────────────────────────────────────────────
def _vivo(pid):
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:
        return Path(f"/proc/{pid}/stat").read_text(encoding="utf-8").split()[2] != "Z"
    except OSError:
        return True


def _espera_muerto(pid):
    for _ in range(40):
        if not _vivo(pid):
            return True
        time.sleep(0.1)
    return False


@pytest.mark.skipif(sys.platform == "win32", reason="procesos POSIX")
def test_handshake_fallido_limpia_el_hijo_al_momento(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_MCP_START_S", "1")
    monkeypatch.setenv("ANDROMEDA_MCP_DISCOVER_S", "0.5")
    pids = []
    for i in range(3):                                           # reintentos: ningún hijo acumulado
        pidf = tmp_path / f"p{i}"
        c = MCPStdioClient("mudo", [sys.executable, str(FIX), str(pidf)], env={"PATH": os.environ.get("PATH", "")})
        assert run(asyncio.wait_for(c.connect(), 30)) is False
        pids.append(int(pidf.read_text()))
    assert all(_espera_muerto(p) for p in pids)


@pytest.mark.skipif(sys.platform == "win32", reason="procesos POSIX")
def test_cancelar_la_conexion_limpia_el_hijo(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_MCP_START_S", "30")
    monkeypatch.setenv("ANDROMEDA_MCP_DISCOVER_S", "30")
    pidf = tmp_path / "p"
    c = MCPStdioClient("mudo", [sys.executable, str(FIX), str(pidf)], env={"PATH": os.environ.get("PATH", "")})

    async def flujo():
        t = asyncio.ensure_future(c.connect())
        for _ in range(100):
            if pidf.exists():
                break
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.3)
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t
    run(flujo())
    assert _espera_muerto(int(pidf.read_text()))


# ── N3-011 / N3-012 (manager) ───────────────────────────────────────────────
def _mgr(monkeypatch, tmp_path, fabrica):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    import app.mcp.manager as mm
    monkeypatch.setattr(mm, "MCPStdioClient", fabrica)
    m = mm.MCPManager()
    monkeypatch.setattr(m, "_load_config", lambda: {"servers": {"srv": {"command": ["x"], "enabled": True}}})
    return m


def _fabrica(evento=None, creados=None):
    class C:
        last_error = ""

        def __init__(self, server_id="", command=None, env=None):
            self.server_id, self.alive, self.cerrado = server_id, False, False
            self.tools = [MCPTool("t1", "d", {"type": "object"}, server_id)]
            (creados if creados is not None else []).append(self)

        @property
        def connected(self):
            return self.alive

        async def connect(self):
            if evento is not None:
                await evento.wait()
            self.alive = True
            return True

        async def disconnect(self):
            self.alive, self.cerrado = False, True

        async def call_tool(self, n, a):
            return MCPResult(tool_name=n, server_id=self.server_id, content=[])
    return C


def test_desactivar_durante_el_handshake_no_reinserta_el_cliente(monkeypatch, tmp_path):
    creados = []

    async def flujo():
        ev = asyncio.Event()
        m = _mgr(monkeypatch, tmp_path, _fabrica(ev, creados))
        t = asyncio.ensure_future(m.connect_one("srv"))
        await asyncio.sleep(0.05)
        await m.disconnect_one("srv")                 # el usuario desactiva mientras conecta
        ev.set()
        res = await t
        return m, res
    m, res = run(flujo())
    assert res["connected"] is False and "srv" not in m._clients and "srv" not in m._status
    assert creados[0].cerrado is True and not any(t.server_id == "srv" for t in m.tools)


def test_dos_connects_concurrentes_tienen_un_solo_dueno(monkeypatch, tmp_path):
    creados = []

    async def flujo():
        ev = asyncio.Event()
        m = _mgr(monkeypatch, tmp_path, _fabrica(ev, creados))
        a = asyncio.ensure_future(m.connect_one("srv"))
        b = asyncio.ensure_future(m.connect_one("srv"))
        await asyncio.sleep(0.05)
        ev.set()
        return m, await a, await b
    m, ra, rb = run(flujo())
    assert len(creados) == 1 and ra["connected"] and rb["connected"] and m._clients["srv"] is creados[0]


def test_reconectar_tras_desactivar_no_se_une_al_intento_caducado(monkeypatch, tmp_path):
    creados = []

    async def flujo():
        ev = asyncio.Event()
        m = _mgr(monkeypatch, tmp_path, _fabrica(ev, creados))
        a = asyncio.ensure_future(m.connect_one("srv"))
        await asyncio.sleep(0.05)
        await m.disconnect_one("srv")
        b = asyncio.ensure_future(m.connect_one("srv"))      # activar de nuevo
        await asyncio.sleep(0.05)
        ev.set()
        return m, await a, await b
    m, ra, rb = run(flujo())
    assert ra["connected"] is False and rb["connected"] is True
    assert m._clients["srv"] is creados[-1] and sum(1 for c in creados if c.alive) == 1


def test_estado_usa_connected_y_cliente_muerto_no_ofrece_herramientas(monkeypatch, tmp_path):
    creados = []

    async def flujo():
        m = _mgr(monkeypatch, tmp_path, _fabrica(None, creados))
        await m.connect_one("srv")
        return m
    m = run(flujo())
    assert m.status_of("srv", True)["status"] == "conectado" and any(t.server_id == "srv" for t in m.tools)
    creados[0].alive = False                              # el proceso murió; sigue en el dict
    assert m.status_of("srv", True)["status"] != "conectado"
    assert not any(t.server_id == "srv" for t in m.tools) and m.find_tool("srv", "t1") is None
    assert not m.has_external_tools


# ── N3-013 ──────────────────────────────────────────────────────────────────
def _paginas(*paginas):
    """Cliente cuyo tools/list devuelve las páginas dadas; None = fallo de esa página."""
    c = MCPStdioClient("s", ["x"])
    c._connected = True
    it = iter(paginas)

    async def req(method, params, timeout=30.0):
        return next(it, None)
    c._request = req
    return c


def _t(n):
    return {"name": n, "inputSchema": {}}


def test_catalogo_vacio_valido_sustituye_al_anterior():
    c = _paginas({"tools": [_t("a")]})
    run(c._load_tools())
    assert [t.name for t in c.tools] == ["a"]
    c._request = _paginas({"tools": []})._request
    assert run(c._load_tools()) is True and c.tools == []


def test_pagina_segunda_fallida_conserva_lo_anterior_como_obsoleto():
    c = _paginas({"tools": [_t("a")]})
    run(c._load_tools())
    c._request = _paginas({"tools": [_t("b")], "nextCursor": "c1"}, None)._request
    assert run(c._load_tools()) is False
    assert [t.name for t in c.tools] == ["a"] and c.tools_stale() and c.tools_snapshot_ok is False


def test_cursor_repetido_no_certifica_un_parcial():
    c = _paginas({"tools": [_t("a")]})
    run(c._load_tools())
    c._request = _paginas({"tools": [_t("b")], "nextCursor": "x"}, {"tools": [_t("c")], "nextCursor": "x"})._request
    assert run(c._load_tools()) is False and [t.name for t in c.tools] == ["a"]


def test_paginacion_completa_se_certifica():
    c = _paginas({"tools": [_t("b")], "nextCursor": "c1"}, {"tools": [_t("a")]})
    assert run(c._load_tools()) is True and [t.name for t in c.tools] == ["a", "b"]


# ── N3-024 ──────────────────────────────────────────────────────────────────
POL = perm.Policy(network=perm.Network.ALLOWLIST, allowed_domains=("example.org",))


def _red(args=None, host=""):
    return perm.decide(perm.ToolCall("user", "fetch_url", args or {}, risk="network", host=host), POL)


def test_allowlist_sin_host_ni_url_se_deniega():
    d = _red({})
    assert d.kind == "deny" and "destino" in d.reason


def test_allowlist_deriva_el_host_de_la_url_de_los_argumentos():
    assert _red({"url": "https://docs.example.org/x"}).kind == "allow"
    assert _red({"url": "https://evil.com/x"}).kind == "deny"
    assert _red({"url": "https://example.org.evil.com/"}).kind == "deny"
    assert _red({"url": "https://good@evil.com/"}).kind == "deny"
    assert _red({"url": "https://example.org\\@evil.com/"}).kind == "deny"
    assert _red({"url": "https://EXAMPLE.org./x"}).kind == "allow"          # mayúsculas y punto final


def test_host_aprobado_distinto_de_la_url_no_pasa():
    assert _red({"url": "https://evil.com/"}, host="example.org").kind == "deny"
    assert _red({"url": "https://a.example.org/"}, host="a.example.org").kind == "allow"
    assert _red({}, host="docs.example.org").kind == "allow"


def test_red_activada_sin_allowlist_no_cambia():
    p = perm.Policy(network=perm.Network.ON)
    assert perm.decide(perm.ToolCall("user", "fetch_url", {}, risk="network"), p).kind == "allow"


# ── N3-028 (estado y rutas) ─────────────────────────────────────────────────
def test_estado_migra_cadenas_y_descarta_basura(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    from app.mcp import state
    (tmp_path / "mcp_state.json").write_text(json.dumps({"enabled": {"a": "false", "b": "true", "c": True, "d": [1], "e": 0}}))
    assert state.overrides() == {"a": False, "b": True, "c": True, "e": False}
    (tmp_path / "mcp_state.json").write_text("[1]")
    assert state.overrides() == {}
    for malo in ("false", 1, None):
        with pytest.raises(TypeError):
            state.set_enabled("x", malo)
    assert state.overrides() == {}


def test_toggle_y_call_rechazan_tipos_ambiguos_sin_efecto(shared_client, tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    from app.mcp import state
    for cuerpo in ({"enabled": "false"}, {"enabled": 1}, {}, [], "x"):
        r = shared_client.put("/api/mcp/servers/filesystem", json=cuerpo)
        assert r.status_code == 400, cuerpo
    assert state.overrides() == {}
    assert shared_client.post("/api/mcp/call", json=["read_file"]).status_code == 400
    assert shared_client.post("/api/mcp/changes/approve", json=["x"]).status_code == 400
