"""AND-56: resultados tipados con provenance/unknown, reglas cruzadas y reparación acotada."""
import asyncio
import json

from app.core import typed_result as tr


def c(v, src="doc.pdf p1"):
    return {"value": v, "provenance": {"source": src}, "unknown": False}


DESC = {"value": None, "provenance": None, "unknown": True}
SPEC = tr.table_spec({"concepto": "str", "importe": "money", "inicio": "date", "fin": "date"}, date_order=("inicio", "fin"))


def fila(imp=("EUR", 10), ini="2026-01-01", fin="2026-02-01"):
    return {"concepto": c("x"), "importe": c({"amount": imp[1], "currency": imp[0]}), "inicio": c(ini), "fin": c(fin)}


def test_tabla_valida_y_unknown_sin_evidencia():
    r = fila()
    r["fin"] = DESC
    assert tr.validate(SPEC, {"rows": [fila(), r]}).ok


def test_fecha_imposible_falla_aunque_el_json_sea_valido():
    o = tr.validate(SPEC, {"rows": [fila(ini="2026-02-30")]})
    assert not o.ok and any("fecha imposible" in e for e in o.errors) and o.data is None


def test_moneda_incompatible_y_desconocida():
    o = tr.validate(SPEC, {"rows": [fila(("EUR", 1)), fila(("USD", 2))]})
    assert not o.ok and any("moneda incompatible" in e for e in o.errors)
    assert any("moneda desconocida" in e for e in tr.validate(SPEC, {"rows": [fila(("XXX", 1))]}).errors)


def test_orden_de_fechas_y_provenance_obligatoria():
    assert any("posterior" in e for e in tr.validate(SPEC, {"rows": [fila(ini="2026-03-01", fin="2026-01-01")]}).errors)
    r = fila()
    r["concepto"] = {"value": "x", "provenance": None, "unknown": False}
    assert any("provenance" in e for e in tr.validate(SPEC, {"rows": [r]}).errors)
    r["concepto"] = {"value": None, "provenance": None, "unknown": False}      # sin evidencia pero sin declararlo unknown
    assert not tr.validate(SPEC, {"rows": [r]}).ok


def test_reparacion_maximo_dos_intentos():
    llamadas = []

    async def mal(msgs, opts):
        llamadas.append(opts)
        return {"content": json.dumps({"rows": [fila(ini="2026-02-30")]})}
    o = asyncio.run(tr.run_with_repair(mal, [{"role": "user", "content": "x"}], SPEC))
    assert not o.ok and o.attempts == 2 and len(llamadas) == 2 and o.recoverable and o.auto_execute is False
    assert all(x == {} for x in llamadas)                                       # sin constrained decoding: solo validador local

    secuencia = iter([{"content": "no json"}, {"content": json.dumps({"rows": [fila()]})}])

    async def repara(msgs, opts):
        return next(secuencia)
    o = asyncio.run(tr.run_with_repair(repara, [], SPEC, constrained=True))
    assert o.ok and o.attempts == 2


def test_plan_solo_lectura_no_se_ejecuta_solo():
    ok = {"objective": c("revisar"), "steps": [{"action": "leer a.txt", "read_only": True}]}
    o = tr.validate(tr.READONLY_PLAN_SPEC, ok)
    assert o.ok and o.auto_execute is False
    mal = {**ok, "steps": [{"action": "borrar a.txt", "read_only": False}]}
    assert not tr.validate(tr.READONLY_PLAN_SPEC, mal).ok
