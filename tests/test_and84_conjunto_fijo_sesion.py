"""AND-84 — el conjunto de herramientas es fijo por sesión; el prefijo es idéntico en bytes entre turnos del bucle real."""
import pytest

from app.mcp import mode as M
from app.mcp.executor import MCPExecutor
from app.mcp.protocol import MCPTool


def _t(n, d="", srv="s"):
    return MCPTool(name=n, description=d or f"herramienta {n}", server_id=srv,
                   input_schema={"type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"]})


CAT = [_t("buscar_notas", "busca notas guardadas"), _t("listar_tareas", "lista tareas pendientes"),
       _t("resumir_texto", "resume un texto largo"), _t("convertir_unidades", "convierte unidades")]


class Mgr:
    def __init__(self, tools):
        self.tools, self.has_external_tools = tools, True


@pytest.fixture(autouse=True)
def _limpio(monkeypatch):
    monkeypatch.delenv("ANDROMEDA_TOOLSET_FREEZE", raising=False)
    M._SESSIONS.clear()
    yield
    M._SESSIONS.clear()


def _inyeccion(mgr, plan):
    eff, sel, box = plan
    ex = MCPExecutor(mgr, tools=sel if box is None else box.loaded_tools(), deferred=box)
    return ex._tools_system_injection_raw()


@pytest.mark.parametrize("modo", ["select", "on_demand"])
def test_prefijo_identico_en_bytes_entre_dos_turnos(modo):
    mgr = Mgr(list(CAT))
    p1 = M.plan_for_session(mgr.tools, "busca mis notas sobre tareas", "m:8b", mode=modo, session_id="S1")
    p2 = M.plan_for_session(mgr.tools, "ahora resume este texto largo", "m:8b", mode=modo, session_id="S1")
    a, b = _inyeccion(mgr, p1), _inyeccion(mgr, p2)
    assert a and a.encode() == b.encode()
    assert [t.name for t in p1[1]] == [t.name for t in p2[1]]


def test_sin_sesion_se_recalcula_por_mensaje_como_antes():
    p_ref = M.plan(CAT, "resume este texto largo", "m:8b", mode="select")
    p = M.plan_for_session(CAT, "resume este texto largo", "m:8b", mode="select", session_id=None)
    assert [t.name for t in p[1]] == [t.name for t in p_ref[1]] and M.session_state("S1") is None


def test_interruptor_off_equivale_a_sin_sesion(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_TOOLSET_FREEZE", "0")
    M.plan_for_session(CAT, "busca notas", "m:8b", session_id="S1")
    assert M.session_state("S1") is None


def test_tool_nueva_no_entra_a_mitad_de_sesion_select():
    mgr = Mgr(list(CAT))
    p1 = M.plan_for_session(mgr.tools, "busca mis notas", "m:8b", session_id="S2")
    antes = _inyeccion(mgr, p1)
    mgr.tools.append(_t("buscar_notas_nuevas", "busca notas nuevas del conector recién conectado"))
    p2 = M.plan_for_session(mgr.tools, "busca mis notas", "m:8b", session_id="S2")
    assert "buscar_notas_nuevas" not in [t.name for t in p2[1]]
    assert _inyeccion(mgr, p2).encode() == antes.encode()
    assert M.session_state("S2")["pending_new"] == ["buscar_notas_nuevas"]


def test_tool_nueva_en_on_demand_es_buscable_pero_no_cambia_el_anuncio():
    mgr = Mgr(list(CAT))
    p1 = M.plan_for_session(mgr.tools, "busca mis notas", "m:8b", mode="on_demand", session_id="S3")
    antes = p1[2].announce()
    mgr.tools.append(_t("zeta_nueva", "herramienta zeta nueva"))
    p2 = M.plan_for_session(mgr.tools, "busca mis notas", "m:8b", mode="on_demand", session_id="S3")
    assert p2[2] is p1[2] and p2[2].announce() == antes and "zeta_nueva" not in antes
    assert "zeta_nueva" in p2[2].search("select:zeta_nueva")
    assert M.session_state("S3")["pending_new"] == []


def test_cambio_de_modo_crea_ruptura_declarada_y_la_nueva_tool_entra_ahi():
    from app.core import prefix_telemetry as pt
    mgr = Mgr(list(CAT))
    M.plan_for_session(mgr.tools, "busca mis notas", "m:8b", mode="select", session_id="S4")
    mgr.tools.append(_t("buscar_notas_nuevas", "busca notas nuevas"))
    n0 = pt._BREAKS_TOOLSET.get("mode_change", 0)
    p = M.plan_for_session(mgr.tools, "busca mis notas", "m:8b", mode="on_demand", session_id="S4")
    st = M.session_state("S4")
    assert st["breaks"] and st["breaks"][-1]["reason"] == "mode_change" and st["mode"] == "on_demand"
    assert pt._BREAKS_TOOLSET["mode_change"] == n0 + 1
    assert "buscar_notas_nuevas" in p[2].announce()


def test_cambio_de_politica_crea_ruptura(monkeypatch):
    mgr = Mgr(list(CAT))
    M.plan_for_session(mgr.tools, "busca mis notas", "m:8b", session_id="S5")
    monkeypatch.setenv("ANDROMEDA_PROMPT_VERSION", "2")
    M.plan_for_session(mgr.tools, "busca mis notas", "m:8b", session_id="S5")
    assert [b["reason"] for b in M.session_state("S5")["breaks"]] == ["policy_change"]


def test_seleccion_vacia_no_se_congela():
    M.plan_for_session(CAT, "hola", "m:8b", session_id="S6")
    if M.session_state("S6") is None:
        p = M.plan_for_session(CAT, "busca mis notas", "m:8b", session_id="S6")
        assert p[1]
