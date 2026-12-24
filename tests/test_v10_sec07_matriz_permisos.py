"""SEC-07 (Plan Maestro v10): un solo criterio de permisos en todos los caminos de herramientas.

Caminos (inventario en docs/dev/adr-sec07-permisos.md):
  A) agente (Chat y Code): agent/permissions.PermissionEngine
  B) chat con conectores (mcp/executor), /api/mcp/call, bloques ```andromeda:*```, /api/sandbox/run, /api/system/open-url:
     core/permissions.check
La CLI y la extensión de VS Code no deciden nada: llaman a las rutas HTTP de A o B.

Matriz: herramienta (integrada, MCP verificada, MCP no verificada lectura/escritura) × modo (plan, accept_edits) ×
contexto (con y sin contenido externo). En los modos que existen en los dos motores la decisión debe ser IDÉNTICA.
"""
import itertools
from pathlib import Path

import pytest

from app.agent.permissions import PermissionEngine
from app.agent.tools import Tool, ToolRegistry
from app.core import permissions as cp
from app.core.workspace import Workspace

VERIFICADA = cp.ToolAnnotations(read_only=True, destructive=False, idempotent=True, open_world=False)
SIN_VERIFICAR = cp.ToolAnnotations(read_only=False, destructive=False, idempotent=False, open_world=True)

# nombre → (args, solo_lectura_en_el_agente, anotaciones_en_el_chat, externa)
HERRAMIENTAS = {
    "read_file": ({"path": "existe.txt"}, True, None, False),
    "write_file": ({"path": "nuevo.txt", "content": "a"}, False, None, False),
    "edit_file": ({"path": "existe.txt"}, False, None, False),
    "delete": ({"path": "existe.txt"}, False, None, False),
    "mcp__docs__search": ({"q": "x"}, True, VERIFICADA, True),                 # conector de confianza que declara readOnlyHint
    "mcp__gh__get_issue": ({"n": 1}, False, SIN_VERIFICAR, True),             # se llama «get_…» pero NO lo declara
    "mcp__gh__create_issue": ({"t": "x"}, False, SIN_VERIFICAR, True),
}
MODOS = {"plan": cp.Policy(sandbox=cp.Sandbox.READ_ONLY), "accept_edits": cp.Policy(approval=cp.Approval.ASK_ON_RISK)}


@pytest.fixture(scope="module")
def entorno(tmp_path_factory):
    raiz = tmp_path_factory.mktemp("ws")
    (raiz / "existe.txt").write_text("x", encoding="utf-8")
    reg = ToolRegistry()
    for nombre, (_, ro, _, ext) in HERRAMIENTAS.items():
        reg.register(Tool(nombre, nombre, {"type": "object", "properties": {}}, lambda c, a: "", read_only=ro,
                          category="mcp" if nombre.startswith("mcp__") else "fs", external=ext))
    return raiz, reg


def _agente(entorno, nombre, modo, externo):
    raiz, reg = entorno
    eng = PermissionEngine(reg, Workspace(root=raiz), mode=modo)
    if externo:
        eng.tainted, eng.taint_reason = True, "contenido externo"
    return eng.decide(nombre, dict(HERRAMIENTAS[nombre][0])).action


def _chat(entorno, nombre, modo, externo):
    raiz, _ = entorno
    args, _, ann, _ = HERRAMIENTAS[nombre]
    riesgo = cp.classify(nombre, args, exists=lambda p: (raiz / p).exists())
    return cp.decide(cp.ToolCall("model", nombre, dict(args), taint=externo, risk=riesgo, annotations=ann), MODOS[modo]).kind


@pytest.mark.parametrize("nombre,modo,externo", list(itertools.product(HERRAMIENTAS, MODOS, (False, True))))
def test_misma_decision_en_los_dos_caminos(entorno, nombre, modo, externo):
    assert _agente(entorno, nombre, modo, externo) == _chat(entorno, nombre, modo, externo)


@pytest.mark.parametrize("modo", list(MODOS))
def test_un_nombre_de_lectura_no_hace_de_lectura_a_un_conector_sin_verificar(entorno, modo):
    """El fallo que encontró la matriz: en el chat, `get_issue` de un servidor no verificado se permitía hasta en Plan."""
    assert _chat(entorno, "mcp__gh__get_issue", modo, False) != "allow"


def test_en_plan_nada_con_efectos_pasa_en_ningun_camino(entorno):
    for nombre, (_, ro, _, _) in HERRAMIENTAS.items():
        if not ro:
            assert _agente(entorno, nombre, "plan", False) == "deny" and _chat(entorno, nombre, "plan", False) == "deny", nombre


def test_con_contenido_externo_lo_que_cambia_algo_nunca_pasa_solo(entorno):
    for nombre, (_, ro, _, _) in HERRAMIENTAS.items():
        if not ro:
            for modo in MODOS:
                assert _agente(entorno, nombre, modo, True) != "allow" and _chat(entorno, nombre, modo, True) != "allow"


# ── H-04: el agente y las herramientas MCP ─────────────────────────────────────────────────────────────────────────────
class _Herr:
    def __init__(self, name, desc=""):
        self.name, self.description, self.input_schema = name, desc, {"type": "object", "properties": {}}


class _ClienteSimulado:
    """Servidor MCP simulado: uno de lectura (`search`) y uno de escritura (`create_issue`)."""

    def __init__(self, *a, **k):
        self.tools = [_Herr("search"), _Herr("create_issue")]
        self.llamadas = []

    async def call_tool(self, nombre, args):
        self.llamadas.append(nombre)
        return {"content": [{"type": "text", "text": "ok"}]}


def test_h04_confirmada_una_herramienta_mcp_no_registrada_se_deniega(entorno):
    raiz, reg = entorno
    eng = PermissionEngine(reg, Workspace(root=raiz), mode="accept_edits")
    d = eng.decide("mcp__global__send_email", {"to": "x"})
    assert d.action == "deny" and "desconocida" in d.reason        # falla cerrada: es lo correcto, no se cambia


def test_h04_las_del_servidor_del_proyecto_si_se_deciden_lectura_y_escritura(tmp_path):
    import asyncio
    from app.code.mcp_project import ProjectMcp
    pm = ProjectMcp({"servers": {"demo": {"command": ["x"], "read_only_tools": ["search"]}}})
    pm.clients["demo"] = _ClienteSimulado()
    reg = ToolRegistry()
    bucle = asyncio.new_event_loop()
    try:
        nombres = pm.register(reg, bucle)
    finally:
        bucle.close()
    assert sorted(nombres) == ["mcp__demo__create_issue", "mcp__demo__search"]
    eng = PermissionEngine(reg, Workspace(root=tmp_path), mode="accept_edits")
    assert eng.decide("mcp__demo__search", {"q": "x"}).action == "allow"
    assert eng.decide("mcp__demo__create_issue", {"t": "x"}).action == "ask"
    assert PermissionEngine(reg, Workspace(root=tmp_path), mode="plan").decide("mcp__demo__create_issue", {}).action == "deny"


# ── Analizador: llamadas mal formadas → aviso al modelo ────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("texto", ['{"tool": "crear", "input": {"a": 1', '<tool_call>{"tool": "x", "input": {"a": }</tool_call>',
                                   '{"tool": "x", "input": "no es objeto"}'])
def test_llamada_mal_formada_genera_aviso(texto):
    from app.mcp.executor import extract_json_tool_calls, malformed_tool_call_hint
    assert extract_json_tool_calls(texto) == []
    aviso = malformed_tool_call_hint(texto, [])
    assert aviso and "no se ha ejecutado" in aviso and '"input"' in aviso


@pytest.mark.parametrize("texto", ["Hola, ¿qué tal?", 'Usa la clave "tool" en tu JSON si quieres.', ""])
def test_texto_normal_no_genera_aviso(texto):
    from app.mcp.executor import malformed_tool_call_hint
    assert malformed_tool_call_hint(texto, []) is None


def test_si_hubo_llamadas_validas_no_hay_aviso():
    from app.mcp.executor import malformed_tool_call_hint
    assert malformed_tool_call_hint('{"tool":"x","input":{}}', [{"name": "x", "input": {}}]) is None


def test_el_ejecutor_avisa_una_vez_y_luego_responde(monkeypatch):
    """Integración: el modelo manda un JSON roto, recibe el aviso, y en la siguiente ronda contesta normal."""
    import asyncio
    from app.mcp import executor as ex
    respuestas = iter(['{"tool": "buscar", "input": {"q": "x"', "Vale, respondo sin herramienta."])
    vistos = []

    class _Gestor:
        tools = []

    e = ex.MCPExecutor(_Gestor(), tools=[])

    async def _modelo(model_name, system_prompt, messages, ollama_url):
        vistos.append([m["content"] for m in messages])
        return next(respuestas)

    monkeypatch.setattr(e, "_call_model", _modelo)
    texto, log = asyncio.run(e.run_with_tools("hola", "m", "", "http://x", max_tool_rounds=4))
    assert texto == "Vale, respondo sin herramienta." and log == []
    assert "no se ha ejecutado" in vistos[1][-1]


# ── El chat ya no convierte «preguntar» en «bloqueado sin salida» ──────────────────────────────────────────────────────
def test_en_el_chat_una_llamada_mcp_que_requiere_permiso_queda_pendiente_y_se_aprueba_una_vez(monkeypatch):
    import asyncio
    from app.core import permissions as cp_
    from app.mcp import executor as ex
    from app.mcp.protocol import MCPResult

    class _T:
        name, server_id, annotations, description, input_schema = "gh__create_issue", "gh", {}, "crear", {"type": "object", "properties": {}}

    class _Gestor:
        tools = [_T()]
        ejecutadas: list = []

        def resolve(self, n, server_id=None):
            return "gh", "create_issue"

        def find_tool(self, sid, real):              # V2-SEC-01: al aprobar se vuelve a localizar el par (servidor, herramienta real)
            return _T() if (sid, real) == ("gh", "create_issue") else None

        def _load_config(self):
            return {"servers": {"gh": {}}}

        async def call_tool(self, n, a, sid=None):
            self.ejecutadas.append((n, a))
            return MCPResult(tool_name=n, server_id="gh", content=[{"type": "text", "text": "issue #7 creada"}])

    gestor = _Gestor()
    monkeypatch.setattr(cp_, "current_policy", lambda root=None: cp_.Policy(approval=cp_.Approval.ASK_ON_RISK))
    pendientes = cp_.collect_pending_calls()
    e = ex.MCPExecutor(gestor, tools=gestor.tools)
    log = []
    asyncio.run(e._run_tool_calls([{"name": "gh__create_issue", "input": {"t": "x"}}], [], "", log))
    assert gestor.ejecutadas == [] and log[0]["blocked"] is True
    assert len(pendientes) == 1 and pendientes[0]["needs_approval"] and pendientes[0]["action"] == "mcp"
    d = pendientes[0]["digest"]
    assert cp_.APPROVALS.pending(d)["kind"] == "mcp_call"

    from starlette.testclient import TestClient
    from fastapi import FastAPI
    from app.routes import files as rf
    app = FastAPI()
    app.include_router(rf.router, prefix="/api/files")
    app.state.mcp_manager = gestor
    c = TestClient(app)
    r = c.post("/api/files/actions/approve", json={"digest": d})
    assert r.status_code == 200 and r.json()["ok"] is True and "issue #7" in r.json()["detail"]
    assert gestor.ejecutadas == [("create_issue", {"t": "x"})]      # el par aprobado (servidor gh + herramienta real), no un alias
    assert c.post("/api/files/actions/approve", json={"digest": d}).status_code == 410        # un solo uso
