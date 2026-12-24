"""V2-HAR-01: argumentos inválidos nunca se ejecutan; agotar presupuesto no relaja la validación; éxito no resetea el global."""
import asyncio
import types

from app.mcp.deferred import MAX_INVALID_TOTAL, MAX_RETRIES, DeferredToolbox


def T(name, schema):
    return types.SimpleNamespace(name=name, description=name, server_id="x", input_schema=schema, annotations={})


SCH = {"type": "object", "properties": {"to": {"type": "string"}, "n": {"type": "integer"}}, "required": ["to"]}


def _box(*tools):
    b = DeferredToolbox(list(tools), "x")
    for t in tools:
        b.available[t.name] = t
        b.loaded[t.name] = t
    return b


def test_falta_obligatorio_aunque_no_haya_properties():
    b = _box(T("solo_req", {"type": "object", "required": ["x"]}))
    _, err = b.prepare_args("solo_req", {})
    assert err and "«x»" in err


def test_additional_properties_false_rechaza_desconocidos():
    b = _box(T("estricta", {"type": "object", "properties": {"a": {"type": "string"}}, "additionalProperties": False}))
    _, err = b.prepare_args("estricta", {"a": "1", "zzz": 2})
    assert err and "zzz" in err
    assert b.prepare_args("estricta", {"a": "1"})[1] is None


def test_agotado_nunca_allow_y_mensaje_terminal():
    b = _box(T("t", SCH))
    errs = [b.prepare_args("t", {"n": 1})[1] for _ in range(MAX_RETRIES + 3)]
    assert all(errs)                                              # jamás None con args inválidos
    assert "NO se ejecuta" in errs[-1] and "Corrígelos" in errs[0]


def test_exito_no_resetea_el_presupuesto_global():
    b = _box(T("t", SCH))
    for _ in range(MAX_INVALID_TOTAL):
        assert b.prepare_args("t", {})[1]
    _, err = b.prepare_args("t", {"to": "valida"})
    assert err and "Presupuesto" in err                           # agotado el global: cero llamadas más


def test_executor_no_ejecuta_con_args_invalidos_4_veces(monkeypatch):
    from app.mcp.executor import MCPExecutor

    class M:
        tools = []
        llamadas = []

        async def call_tool(self, name, args):
            self.llamadas.append((name, args))
            raise AssertionError("no debe ejecutarse")

    m = M()
    ex = MCPExecutor(m, tools=[], deferred=_box(T("t", SCH)))
    for _ in range(5):
        asyncio.run(ex._run_tool_calls([{"name": "t", "input": {"n": "muchos"}}], [], "r", []))
    assert m.llamadas == []
