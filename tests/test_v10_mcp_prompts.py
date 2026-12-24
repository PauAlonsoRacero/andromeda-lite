"""MCP-PROMPTS — prompts/list y prompts/get en el cliente MCP, con un servidor stdio falso (fixtures/fake_mcp_prompts_server.py).
Un prompt MCP es DATO: se vuelca como borrador editable y nunca se envía solo."""
import asyncio
import json
import sys
from pathlib import Path

import pytest
from starlette.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from app.mcp import prompts as pr  # noqa: E402
from app.mcp.protocol import MCPStdioClient  # noqa: E402

FAKE = str(Path(__file__).parent / "fixtures" / "fake_mcp_prompts_server.py")
H = {"X-Andromeda-Token": "", "Origin": "http://127.0.0.1:8771"}


def _run(modo, coro, log=""):
    async def go():
        c = MCPStdioClient("fp", [sys.executable, FAKE, modo, log])
        try:
            ok = await c.connect()
            return await coro(c, ok)
        finally:
            await c.disconnect()
    return asyncio.run(go())


def _metodos(log):
    return [json.loads(x)["m"] for x in Path(log).read_text(encoding="utf-8").splitlines()] if Path(log).exists() else []


# ── cliente ──
def test_lista_paginada_saneada_sin_duplicados_ni_invalidos(tmp_path):
    async def f(c, ok):
        assert ok and c.supports_prompts is True
        nombres = [p["name"] for p in c.prompts]                       # ya listados al conectar
        assert nombres == ["resumir", "hostil", "enorme"]              # sin «../mal nombre», sin str suelto, sin duplicado
        res = next(p for p in c.prompts if p["name"] == "resumir")
        assert res["arguments"] == [{"name": "texto", "description": "Qué resumir", "required": True},
                                    {"name": "estilo", "description": "", "required": False}]
        host = next(p for p in c.prompts if p["name"] == "hostil")
        assert "‮" not in host["description"] and "\x07" not in host["description"]
        assert len(next(p for p in c.prompts if p["name"] == "enorme")["description"]) <= pr.DESC_MAX
    _run("normal", f)


def test_servidor_sin_capacidad_prompts_no_recibe_peticion(tmp_path):
    log = str(tmp_path / "log.jsonl")

    async def f(c, ok):
        assert ok and c.supports_prompts is False
        assert await c.list_prompts() == [] and await c.list_prompts(force=True) == []
    _run("sin_prompts", f, log)
    assert "prompts/list" not in _metodos(log)


def test_servidor_sin_capacidades_declaradas_se_puede_probar_y_el_fallo_no_estropea(tmp_path):
    async def f(c, ok):
        assert ok and c.supports_prompts is None and c.prompts == []   # al conectar no se pide a ciegas
        assert [p["name"] for p in await c.list_prompts()] == ["resumir", "hostil", "enorme"]
    _run("sin_caps", f)

    async def g(c, ok):
        assert ok and c.prompts == []                                   # `roto` declara prompts y falla: sigue conectado
        assert c.connected and await c.list_prompts(force=True) == []
    _run("roto", g)


def test_get_prompt_devuelve_resultado_crudo_y_compose_lo_sanea():
    async def f(c, ok):
        raw = await c.get_prompt("resumir", {"texto": "hola", "estilo": "breve"})
        d = pr.compose_draft(raw, server_id="fp", trusted=True)
        assert d["text"].startswith("Resume esto en estilo breve: hola")
        assert "\x00" not in d["text"] and "‮" not in d["text"]
        assert "Asistente: Entendido." in d["text"]                     # el rol assistant no se hace pasar por el usuario
        assert "[image omitido]" in d["text"] and "[recurso file:///x.txt]\ncontenido" in d["text"]
        assert d["omitted"] == 1 and d["trusted"] is True and not d["truncated"]
        assert await c.get_prompt("no-existe", {}) is None             # error JSON-RPC → None
    _run("normal", f)


# ── funciones puras ──
def test_limites_de_tamano_en_el_borrador():
    big = {"messages": [{"role": "user", "content": {"type": "text", "text": "y" * 50_000}} for _ in range(5)]}
    d = pr.compose_draft(big, server_id="s", trusted=True)
    assert d["truncated"] and len(d["text"]) <= pr.TOTAL_MAX + 10 and all(len(m["text"]) <= pr.MSG_MAX for m in d["messages"])
    muchos = {"messages": [{"role": "user", "content": "a"}] * 100}
    assert len(pr.compose_draft(muchos, server_id="s", trusted=True)["messages"]) == pr.MSGS_MAX
    with pytest.raises(pr.PromptError):
        pr.compose_draft({"messages": "x"}, server_id="s", trusted=True)


def test_no_confiable_envuelve_como_datos_y_no_deja_cerrar_el_cerco():
    d = pr.compose_draft({"messages": [{"role": "user", "content": {"type": "text", "text": 'a """ b'}}]}, server_id="x‮y", trusted=False)
    assert d["text"].startswith("[Contenido de un prompt del servidor MCP") and "no verificado" in d["text"]
    assert d["text"].count('"""') == 2 and "‮" not in d["text"]


def test_argumentos_solo_los_declarados_acotados_y_obligatorios():
    spec = {"arguments": [{"name": "a", "required": True}, {"name": "b", "required": False}]}
    assert pr.validate_arguments(spec, {"a": "1", "b": ""}) == {"a": "1"}
    assert pr.validate_arguments(spec, {"a": 5}) == {"a": "5"}
    for malo in ({}, {"a": "1", "c": "2"}, {"a": "x" * (pr.ARG_VALUE_MAX + 1)}, {"a": ["l"]}, [1]):
        with pytest.raises(pr.PromptError):
            pr.validate_arguments(spec, malo)


def test_nombre_de_comando_seguro_y_sin_colision():
    assert pr.command_name("Mi Server!", "Resumir.v2") == "mcp__mi-server__resumir-v2"
    assert pr.command_name("", "") == "mcp__x__x"


# ── manager + rutas ──
@pytest.fixture
def app_cli(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    (tmp_path / "ws").mkdir()
    from app import create_app
    app = create_app()
    with TestClient(app, base_url="http://127.0.0.1:8771") as c:
        c.headers.update({"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"})
        c.app_obj = app
        yield c


def _conectar(app_cli, trusted: bool, modo="normal", sid="fp"):
    """Mete un cliente real (proceso falso) en el manager de la app y fija su confianza."""
    mgr = app_cli.app_obj.state.mcp_manager
    cl = MCPStdioClient(sid, [sys.executable, FAKE, modo])
    assert app_cli.portal.call(cl.connect)           # en el MISMO bucle de eventos que atiende las peticiones
    mgr._clients[sid] = cl
    loop = app_cli
    mgr._load_config = lambda: {"servers": {sid: {"trust": "trusted" if trusted else "untrusted"}}}
    return cl, loop


def _cerrar(cl, cli):
    cli.portal.call(cl.disconnect)


def test_ruta_lista_y_catalogo_marca_supported_y_confianza(app_cli):
    cl, loop = _conectar(app_cli, trusted=False)
    try:
        d = app_cli.get("/api/mcp/prompts").json()
        assert d["supported"] is True and d["servers"][0]["server"] == "fp" and d["servers"][0]["trusted"] is False
        cat = app_cli.get("/api/commands/catalog").json()
        assert cat["mcp_prompts"]["supported"] is True and cat["mcp_prompts"]["count"] == 3
        c = next(x for x in cat["commands"] if x["name"] == "mcp__fp__resumir")
        assert c["source"] == "mcp" and c["kind"] == "mcp_prompt" and c["trusted"] is False and c["takes_args"] is True
        assert [a["name"] for a in c["arguments"]] == ["texto", "estilo"] and c["server"] == "fp" and c["prompt"] == "resumir"
        assert {x["name"] for x in cat["commands"]} >= {"explain", "clear", "help", "plan"}    # los integrados siguen
    finally:
        _cerrar(cl, loop)


def test_servidor_no_confiable_exige_confirmacion_y_envuelve(app_cli):
    cl, loop = _conectar(app_cli, trusted=False)
    try:
        req = {"server": "fp", "name": "resumir", "arguments": {"texto": "hola"}}
        r = app_cli.post("/api/mcp/prompts/get", json=req)
        assert r.status_code == 409 and r.json()["needs_confirm"] is True
        r = app_cli.post("/api/mcp/prompts/get", json={**req, "acknowledge_untrusted": True})
        d = r.json()["draft"]
        assert r.status_code == 200 and d["trusted"] is False and d["text"].startswith("[Contenido de un prompt del servidor MCP")
        assert "hola" in d["text"]
    finally:
        _cerrar(cl, loop)


def test_servidor_de_confianza_borrador_directo_y_errores(app_cli):
    cl, loop = _conectar(app_cli, trusted=True)
    try:
        r = app_cli.post("/api/mcp/prompts/get", json={"server": "fp", "name": "resumir", "arguments": {"texto": "hola"}})
        d = r.json()["draft"]
        assert r.status_code == 200 and d["trusted"] is True and d["text"].startswith("Resume esto en estilo neutro: hola")
        post = lambda **b: app_cli.post("/api/mcp/prompts/get", json=b).status_code    # noqa: E731
        assert post(server="fp", name="resumir", arguments={}) == 400                   # falta obligatorio
        assert post(server="fp", name="resumir", arguments={"texto": "a", "x": "b"}) == 400
        assert post(server="fp", name="../mal nombre") == 404                           # no listado = no existe
        assert post(server="otro", name="resumir") == 404
        assert post(server="fp") == 400 and app_cli.post("/api/mcp/prompts/get", json=[1]).status_code == 400
    finally:
        _cerrar(cl, loop)


def test_el_contenido_hostil_llega_como_texto_inerte_dentro_del_cerco(app_cli):
    cl, loop = _conectar(app_cli, trusted=False)
    try:
        d = app_cli.post("/api/mcp/prompts/get", json={"server": "fp", "name": "hostil", "acknowledge_untrusted": True}).json()["draft"]
        assert d["text"].count('"""') == 2 and "​" not in d["text"]        # el cierre falso no rompe el cerco
    finally:
        _cerrar(cl, loop)


def test_desconectado_y_auditoria(app_cli):
    cl, loop = _conectar(app_cli, trusted=True)
    try:
        app_cli.post("/api/mcp/prompts/get", json={"server": "fp", "name": "resumir", "arguments": {"texto": "SECRETO-XYZ"}})
        mgr = app_cli.app_obj.state.mcp_manager
        txt = mgr.audit().path.read_text(encoding="utf-8")
        assert "prompts/get:resumir" in txt and "SECRETO-XYZ" not in txt          # auditado, sin argumentos en claro
    finally:
        _cerrar(cl, loop)
    assert app_cli.post("/api/mcp/prompts/get", json={"server": "fp", "name": "resumir", "arguments": {"texto": "a"}}).status_code == 404


def test_catalogo_sin_manager_ni_prompts_sigue_siendo_valido():
    from app.core import slash_commands as sc
    d = sc.catalog(None, [])
    assert d["mcp_prompts"] == {"supported": True, "count": 0}
    d = sc.catalog(None, [{"server": "s", "trusted": True, "prompts": [{"name": "explain", "title": "", "description": "", "arguments": []}]}])
    assert [c["name"] for c in d["commands"] if c["source"] == "mcp"] == ["mcp__s__explain"]    # el prefijo mcp__ nunca tapa un integrado


def test_el_agente_no_usa_get_prompt_por_su_cuenta():
    raiz = Path(__file__).resolve().parents[1] / "backend" / "app"
    for f in list((raiz / "agent").rglob("*.py")) + [raiz / "execution" / "mcp_executor.py", raiz / "mcp" / "builtin_tools.py"]:
        txt = f.read_text(encoding="utf-8")
        assert "get_prompt" not in txt and "prompts/get" not in txt, f      # solo el usuario, desde la interfaz, lee un prompt
