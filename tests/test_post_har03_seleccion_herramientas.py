"""POST-HAR-03 (parte verificable sin modelo real): el selector no concede permisos, las herramientas raras siguen siendo
alcanzables, nombres parecidos no se confunden, catálogo vacío/enorme acotado, modo `full` de recuperación y catálogo versionado.
NO mide éxito/tokens/latencia con modelos reales (eval/tools/ondemand.py lo hace; sin ejecutar aquí)."""
import pytest

from app.core import permissions as perm
from app.core.permissions import ToolCall
from app.core.policy_decl import DeclPolicy
from app.mcp import mode, tool_select as ts
from app.mcp.deferred import DeferredToolbox
from app.mcp.protocol import MCPTool


def _t(name, desc="hace algo", sid="srv", schema=None):
    return MCPTool(name=name, description=desc, input_schema=schema or {"type": "object"}, server_id=sid)


def test_seleccionar_una_herramienta_no_la_autoriza():
    tb = DeferredToolbox([_t("borrar_todo", "borra datos")], "borra")
    tb.search("select:borrar_todo")
    assert "borrar_todo" in tb.loaded
    pol = perm.Policy(decl=DeclPolicy({}, "allow", "t"), approval=perm.Approval.ASK_ON_RISK)
    assert perm.decide(ToolCall("model", "srv__borrar_todo", {}, risk="destructive"), pol).kind == "ask"   # decide el motor


def test_nombres_parecidos_no_se_confunden_en_select():
    tb = DeferredToolbox([_t("enviar_correo"), _t("enviar_correo_masivo")], "x")
    out = tb.search("select:enviar_correo")
    assert "enviar_correo_masivo" not in tb.loaded and "enviar_correo" in tb.loaded and "Herramientas cargadas" in out


def test_herramienta_rara_no_seleccionada_al_primer_intento_es_alcanzable():
    tb = DeferredToolbox([_t("convertir_unidades_astronomicas", "parsecs y años luz")] + [_t(f"otra_{i}") for i in range(5)], "hola")
    assert tb.check_call("convertir_unidades_astronomicas") is not None        # no cargada: no se ejecuta
    primera = tb.search("zzz-sin-relacion")
    assert "convertir_unidades_astronomicas" in primera                         # fallo hacia cargar más: lista todos los nombres
    tb.search("select:convertir_unidades_astronomicas")
    assert tb.check_call("convertir_unidades_astronomicas") is None


def test_catalogo_vacio_y_enorme_acotados():
    assert DeferredToolbox([], "x").search("algo").startswith("No encontré")
    assert mode.plan([], "hola", "qwen3:8b", mode="select")[1] == []
    grande = [_t(f"herramienta_{i}", f"descripción común número {i}") for i in range(3000)]
    tb = DeferredToolbox(grande, "herramienta")
    assert tb.search("herramienta", max_results=10_000).count('"name"') <= 10
    _, sel, _ = mode.plan(grande, "herramienta", "qwen3:8b", mode="select")
    assert len(sel) <= 40


def test_modo_full_es_el_catalogo_elegible_completo_y_respeta_politica():
    herr = [_t("a"), _t("b"), _t("write_file", sid="builtin-fs")]
    cfg = ts.load_routing()
    esperado = [t.name for t in ts.eligible(herr, "hola", cfg)]
    m, sel, tb = mode.plan(herr, "hola", "qwen3:8b", mode="full")
    assert m == "full" and tb is None and [t.name for t in sel] == esperado
    assert mode.configured_mode({"tool_mode": "full"}) == "full" and mode.configured_mode({"tool_mode": "raro"}) == "select"


def test_catalogo_versionado_cambia_con_el_esquema_y_no_con_el_orden():
    a, b = _t("x", schema={"type": "object", "properties": {"p": {"type": "string"}}}), _t("y")
    v = ts.catalog_version([a, b])
    assert v == ts.catalog_version([b, a])
    assert v != ts.catalog_version([_t("x", schema={"type": "object", "properties": {"p": {"type": "integer"}}}), b])
