"""P11: estrategias de bucle por nivel (direct, react, plan_execute, reflexion)."""
import asyncio
import json

from app.core import strategies as st


def guion(respuestas):
    it = iter(respuestas)
    llamadas = []

    async def model(msgs, opts):
        llamadas.append((msgs, opts))
        return next(it)
    model.llamadas = llamadas
    return model


async def tool(nombre, args):
    if nombre == "rompe":
        raise RuntimeError("fallo")
    return f"ok {nombre}"


def test_eleccion_por_nivel_y_forzado():
    assert st.choose("low") == "direct" and st.choose("mid") == "react"
    assert st.choose("high", "code") == "plan_execute" and st.choose("high", "chat") == "react"
    assert st.choose("low", forced="reflexion") == "reflexion" and st.choose("low", forced="raro") == "direct"


def test_direct_una_inferencia():
    m = guion([{"content": "hola", "tokens": 5}])
    r = asyncio.run(st.run("direct", [{"role": "user", "content": "hi"}], m, tool))
    assert r.text == "hola" and r.iterations == 1 and r.tokens == 5


def test_react_tope_tres_iteraciones():
    m = guion([{"content": "", "tool_calls": [{"name": "x", "args": {}}]}] * 5)
    r = asyncio.run(st.run("react", [{"role": "user", "content": "hi"}], m, tool))
    assert r.iterations == 3 and not r.ok


def test_plan_execute_valida_esquema_y_ejecuta_pasos():
    plan = {"pasos": [{"objetivo": "a", "criterio": "x"}, {"objetivo": "b", "criterio": "y"}]}
    m = guion([{"content": json.dumps(plan)}, {"content": "hecho a"}, {"content": "hecho b"}])
    r = asyncio.run(st.run("plan_execute", [{"role": "user", "content": "tarea"}], m, tool))
    assert r.ok and r.text == "hecho a\nhecho b"
    assert m.llamadas[0][1]["format"] == st.PLAN_SCHEMA
    assert {"type": "plan", "pasos": 2} in r.trace


def test_plan_invalido_mas_de_cinco_pasos():
    assert not st.valid_plan({"pasos": [{"objetivo": "a", "criterio": "b"}] * 6})
    m = guion([{"content": "no json"}, {"content": json.dumps({"pasos": []})}])
    r = asyncio.run(st.run("plan_execute", [], m, tool))
    assert not r.ok and r.iterations == 2


def test_plan_replanifica_una_sola_vez():
    plan = {"pasos": [{"objetivo": "a", "criterio": "x"}]}
    atasco = {"content": "", "tool_calls": [{"name": "rompe", "args": {}}]}
    m = guion([{"content": json.dumps(plan)}, atasco, atasco, atasco,          # paso falla (3 iteraciones)
               {"content": json.dumps(plan)},                                 # replan
               atasco, atasco, atasco])                                       # vuelve a fallar: no hay 2.º replan
    r = asyncio.run(st.run("plan_execute", [], m, tool))
    assert sum(1 for e in r.trace if e.get("type") == "replan") == 1


def test_reflexion_guarda_leccion_inferida_y_reintenta():
    guardado = []
    m = guion([{"content": "mal"}, {"content": "Revisa la unidad. Usa metros. Tercera frase sobra."}, {"content": "bien"}])
    r = asyncio.run(st.run("reflexion", [{"role": "user", "content": "x"}], m, tool,
                           verifier=lambda t: (t == "bien", "unidad incorrecta"),
                           save_memory=lambda t, o: guardado.append((t, o))))
    assert r.ok and r.text == "bien"
    assert guardado == [("Revisa la unidad. Usa metros.", "inferido")]
    assert "Lección" in m.llamadas[2][0][-1]["content"]


def test_reflexion_sin_fallo_no_guarda():
    guardado = []
    m = guion([{"content": "bien"}])
    r = asyncio.run(st.run("reflexion", [], m, tool, verifier=lambda t: (True, ""), save_memory=lambda *a: guardado.append(a)))
    assert r.ok and not guardado and r.iterations == 1


def test_flags_de_texto_no_se_convierten_en_bool(tmp_path, monkeypatch):
    from app.core import flags
    monkeypatch.setattr(flags, "_load", lambda s: {"andromeda_prompt_order": "cache_friendly", "andromeda_strategy": "basura"})
    assert flags.get_value(None, "andromeda_prompt_order", ("classic", "cache_friendly")) == "cache_friendly"
    assert flags.get_value(None, "andromeda_strategy", ("auto",) + st.ESTRATEGIAS) == "auto"


def test_explain_incluye_estrategia():
    from fastapi.testclient import TestClient
    from app import create_app
    c = TestClient(create_app())
    d = c.get("/api/routing/explain", params={"q": "hola"}).json()
    assert d["strategy"] in st.ESTRATEGIAS
