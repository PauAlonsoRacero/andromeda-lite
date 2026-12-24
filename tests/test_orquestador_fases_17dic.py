"""17-dic — orquestación por fases: el código elige el modelo de cada tramo (sencillo → pequeño, complejo → grande, verificar →
mediano, salida → pequeño), solo restringe herramientas cuando cambió de modelo para esa fase, vuelve a implementar si el modelo
de una fase restringida intenta editar, y respeta histéresis, tope de cambios, veto tras fallo y estimación de coste."""
import asyncio
from types import SimpleNamespace

import pytest

from app.agent import phase_router as pr

PERF = {
    "grande:27b": {"parametros": "27B", "cuantizacion": "Q4_K_M", "coste": {"tools": {"generacion_tok_s": 20.0}},
                   "herramientas": {"native": {"tools": {"p": 1.0}}}},
    "mediano:12b": {"parametros": "12B", "cuantizacion": "Q4_K_M", "coste": {"tools": {"generacion_tok_s": 100.0}},
                    "herramientas": {"native": {"tools": {"p": 0.95}}}},
    "pequeno:4b": {"parametros": "4B", "cuantizacion": "Q4_K_M", "coste": {"tools": {"generacion_tok_s": 150.0}},
                   "herramientas": {"native": {"tools": {"p": 0.92}}}},
    "flojo:2b": {"parametros": "2B", "cuantizacion": "Q4_K_M", "coste": {"tools": {"generacion_tok_s": 200.0}},
                 "herramientas": {"native": {"tools": {"p": 0.4}}}},
}
INSTALADOS = ["grande:27b", "mediano:12b", "pequeno:4b", "flojo:2b", "nomic-embed-text", "nube:70b-cloud"]


def test_clasifica_fases_por_el_paso_actual_del_plan():
    S = pr.Signals
    plan = [{"text": "Implementar el parser", "status": "in_progress"}, {"text": "Ejecutar las pruebas y medir", "status": "pending"}]
    assert pr.classify(S(plan=plan, rnd=2)) == ("compleja", "paso_compleja")
    plan[0]["status"], plan[1]["status"] = "done", "in_progress"
    assert pr.classify(S(plan=plan, rnd=3))[0] == "verificar"
    assert pr.classify(S(plan=[{"text": "a", "status": "done"}], rnd=3)) == ("salida", "plan_completo")
    resumen = [{"text": "Redactar el resumen final", "status": "in_progress"}]
    assert pr.classify(S(plan=resumen))[0] == "salida"
    a_mitad = [{"text": "Resumir el documento", "status": "in_progress"}, {"text": "Implementar cambios", "status": "pending"}]
    assert pr.classify(S(plan=a_mitad))[0] == "sencilla"                     # un «resumen» a mitad de plan no es la salida
    assert pr.classify(S(plan=[], last_tools=[("x", False), ("y", False)])) == ("compleja", "errores_recientes")
    assert pr.classify(S(plan=[], prompt_complex=True))[0] == "compleja"
    assert pr.classify(S(plan=[], forced="compleja")) == ("compleja", "intento_bloqueado")
    bloqueado = [{"text": "Ejecutar las pruebas y arreglar", "status": "in_progress"}]
    assert pr.classify(S(plan=bloqueado, blocked_step="Ejecutar las pruebas y arreglar")) == ("compleja", "paso_necesita_editar")
    assert pr.step_kind("Generar informe de pruebas") == "verificar"         # verificar gana a salida


def test_niveles_solo_locales_medidos_y_sin_embeddings():
    t = pr.tiers("pequeno:4b", "pequeno:4b", INSTALADOS, PERF, "native", catalog={})
    assert t["grande"][0] == "grande:27b" and "nube:70b-cloud" not in sum(t.values(), [])
    assert "nomic-embed-text" not in sum(t.values(), [])
    assert t["mediano"] == ["mediano:12b"]                                    # entre el más pequeño apto y el grande
    assert t["pequeno"][0] == "pequeno:4b" and "flojo:2b" not in t["pequeno"]  # calidad medida insuficiente: fuera
    assert pr.target_for("verificar", t, "grande:27b") == "mediano:12b"
    assert pr.target_for("salida", t, "grande:27b") == "pequeno:4b"
    vet = pr.tiers("grande:27b", "grande:27b", INSTALADOS, PERF, "native", catalog={}, vetoed={"mediano:12b"})
    assert pr.target_for("verificar", vet, "grande:27b") == "pequeno:4b"     # el mediano vetado cae al pequeño


def test_las_fases_restringidas_solo_quitan_y_conservan_ejecutar():
    tools = {"read_file": True, "write_file": False, "edit_file": False, "run_command": False, "update_plan": False, "cli": False}
    assert pr.hidden_tools("verificar", tools) == {"write_file", "edit_file"}
    assert pr.hidden_tools("salida", tools) == {"write_file", "edit_file", "run_command", "cli"}
    assert pr.hidden_tools("compleja", tools) == set() and pr.hidden_tools("sencilla", tools) == set()


class _Plan:
    def __init__(self, items):
        self.items = items

    def get(self, conv):
        return self.items


def _fake_loop(plan, model="grande:27b"):
    ev, log = [], []
    reg = SimpleNamespace(names=lambda mode=None: ["read_file", "write_file", "update_plan"],
                          get=lambda n: SimpleNamespace(read_only=n == "read_file", external=False))
    return SimpleNamespace(plan_store=_Plan(plan), conv_id="c", spans=[], model=model, mode="act", max_rounds=12, tool_mode="native",
                           num_ctx=32768, events=[], cancel=asyncio.Event(), mailbox=None, _limit_reached=lambda: None,
                           _chat_raw=None, registry=reg, ctx=SimpleNamespace(extra={}), max_seconds=None, _t0=None,
                           _emit=lambda **e: ev.append(e), _log=lambda t, **p: log.append((t, p)), ev=ev, logs=log)


def _router(start="grande:27b", installed=INSTALADOS, **kw):
    act = []

    async def activate(base, m):
        act.append(m)
        return {}
    r = pr.PhaseRouter(start_model=start, base="http://127.0.0.1:11434", installed=lambda: installed,
                       make_chat=lambda m: (lambda msgs, opts: None), activate=activate, profiles=PERF, catalog={}, **kw)
    return r, act


def test_un_plan_de_un_turno_anterior_no_dirige_la_tarea():
    viejo = [{"text": "a", "status": "done"}]
    loop = _fake_loop(viejo)
    r, act = _router()
    asyncio.run(r.at_safe_point(loop, [], 1))
    asyncio.run(r.at_safe_point(loop, [], 2))
    assert r.phase != "salida" and act == [] and not r.hidden


def test_sin_cambio_de_modelo_no_se_restringe_nada():
    plan = []
    loop = _fake_loop(plan)
    r, act = _router(installed=["grande:27b"])                               # solo un modelo: nunca hay carril restringido
    asyncio.run(r.at_safe_point(loop, [], 1))
    plan += [{"text": "Ejecutar las pruebas", "status": "in_progress"}]
    asyncio.run(r.at_safe_point(loop, [], 2))
    assert r.phase == "verificar" and act == [] and r.hidden == set() and r.blocked(loop, "write_file") is None


def test_histeresis_tope_y_bajada_desactivada():
    plan = []
    loop = _fake_loop(plan, model="pequeno:4b")
    r, act = _router(start="pequeno:4b")
    asyncio.run(r.at_safe_point(loop, [], 1))
    plan += [{"text": "Implementar el módulo", "status": "in_progress"}, {"text": "b", "status": "pending"}]
    asyncio.run(r.at_safe_point(loop, [], 2))
    assert act == ["grande:27b"] and loop.model == "grande:27b"
    plan[0]["status"], plan[1] = "done", {"text": "Ejecutar las pruebas", "status": "in_progress"}
    asyncio.run(r.at_safe_point(loop, [], 3))                                 # una ronda después: histéresis
    assert act == ["grande:27b"]
    r.max_switches = 1
    asyncio.run(r.at_safe_point(loop, [], 6))
    assert act == ["grande:27b"]                                              # tope de cambios
    r2, act2 = _router(allow_down=False)
    loop2 = _fake_loop([])
    asyncio.run(r2.at_safe_point(loop2, [], 1))
    loop2.plan_store.items = [{"text": "Ejecutar las pruebas", "status": "in_progress"}, {"text": "x", "status": "pending"}]
    asyncio.run(r2.at_safe_point(loop2, [], 3))
    assert act2 == [] and r2.decide(loop2, r2._signals(loop2, 4), []).why == "bajada_desactivada"


def test_sondeo_que_no_cabe_veta_el_modelo():
    async def budget(base, m, dev):
        return {"peso_gib": 30.0, "kv": SimpleNamespace(bytes_per_token=1e6), "max_ctx": 131072}
    plan = []
    loop = _fake_loop(plan, model="pequeno:4b")
    r, act = _router(start="pequeno:4b", budget=budget, available_gib=lambda: 8.0)
    asyncio.run(r.at_safe_point(loop, [], 1))
    plan += [{"text": "Implementar el módulo", "status": "in_progress"}]
    asyncio.run(r.at_safe_point(loop, [], 2))
    assert act == [] and "grande:27b" in r.vetoed
    assert any(e.get("why") == "no_cabe_en_memoria" for e in loop.ev if e["type"] == "phase_route")


def test_desactivable_por_entorno(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_PHASE_ROUTER", "0")
    assert pr.build(SimpleNamespace(), model="x:7b", base="", make_chat=None, capabilities=None, prompt="") is None


def test_bucle_real_recorre_las_fases_de_pau(tmp_path):
    """pequeño (planifica) → grande (implementa) → mediano (verifica; intenta editar y se bloquea) → grande (corrige) →
    pequeño (redacta). Mismo historial y mismo plan en todo momento."""
    from app.agent.loop import AgentLoop, ModelReply
    from app.agent.plan import PlanStore, register_plan_tools
    from app.agent.tools import ToolContext, default_registry
    from app.core.workspace import Workspace
    root = tmp_path / "ws"
    root.mkdir()
    store = PlanStore(None)
    ctx = ToolContext(Workspace(root=root.resolve(), versions=False))
    ctx.extra.update(plan_store=store, conv_id="c")
    visto: list[tuple[str, list[str], list[str]]] = []
    P = ("Implementar el parser", "Ejecutar las pruebas y medir", "Redactar el resumen final")

    def plan(*st):
        return {"name": "update_plan", "arguments": {"items": [{"text": t, "status": s} for t, s in zip(P, st, strict=True)]}}

    guion = {
        "pequeno:4b": [ModelReply(tool_calls=[plan("in_progress", "pending", "pending")]),
                       ModelReply(tool_calls=[plan("done", "done", "done")]), ModelReply(content="Hecho: parser y pruebas.")],
        "grande:27b": [ModelReply(tool_calls=[{"name": "write_file", "arguments": {"path": "p.py", "content": "x=1\n"}}]),
                       ModelReply(tool_calls=[plan("done", "in_progress", "pending")]),
                       ModelReply(tool_calls=[{"name": "write_file", "arguments": {"path": "p.py", "content": "x=2\n"}}]),
                       ModelReply(tool_calls=[plan("done", "done", "in_progress")])],
        "mediano:12b": [ModelReply(tool_calls=[{"name": "edit_file", "arguments": {"path": "p.py", "old": "x=1", "new": "x=2"}}])],
    }

    def make_chat(name):
        async def chat(msgs, opts):
            tools = [t["function"]["name"] for t in (opts.get("tools") or [])]
            visto.append((name, tools, [m["content"] for m in msgs if m.get("role") == "system"]))
            return guion[name].pop(0)
        return chat

    act = []

    async def activate(base, m):
        act.append(m)
        return {}
    reg = default_registry()
    register_plan_tools(reg)
    loop = AgentLoop(reg, make_chat("pequeno:4b"), ctx, plan_store=store, conv_id="c", model="pequeno:4b", claims_check=False,
                     max_rounds=14)
    loop.phase_router = pr.PhaseRouter(start_model="pequeno:4b", base="http://127.0.0.1:11434", installed=lambda: INSTALADOS,
                                       make_chat=make_chat, activate=activate, profiles=PERF, catalog={})
    res = asyncio.run(loop.run([{"role": "user", "content": "Haz el parser"}]))
    assert act == ["grande:27b", "mediano:12b", "grande:27b", "pequeno:4b"]
    assert [v[0] for v in visto] == ["pequeno:4b", "grande:27b", "grande:27b", "mediano:12b", "grande:27b", "grande:27b",
                                     "pequeno:4b", "pequeno:4b"]
    med = next(v for v in visto if v[0] == "mediano:12b")
    assert "edit_file" not in med[1] and "write_file" not in med[1] and "update_plan" in med[1]
    assert any("FASE: verificación" in s for s in med[2])
    vuelta = visto[4]
    assert vuelta[0] == "grande:27b" and "write_file" in vuelta[1] and any("FASE: implementación" in s for s in vuelta[2])
    final = visto[-1]
    assert "write_file" not in final[1] and any("FASE: salida" in s for s in final[2])
    assert (root / "p.py").read_text() == "x=2\n"                             # la edición del mediano NO se ejecutó
    evs = res.events or loop.events
    assert any(e["type"] == "phase_blocked" and e["name"] == "edit_file" for e in evs)
    assert sum(1 for e in evs if e["type"] == "phase_route" and e.get("action") == "switch") == 4
    assert loop.phase_router.summary()["switches"] == 4 and res.text.startswith("Hecho")


def test_fallo_del_receptor_vuelve_al_anterior_y_lo_veta():
    from app.agent.model_handoff import FallbackChat
    plan = []
    loop = _fake_loop(plan, model="pequeno:4b")

    async def viejo(m, o):
        return "viejo"
    loop._chat_raw = viejo
    r, _ = _router(start="pequeno:4b")
    asyncio.run(r.at_safe_point(loop, [], 1))
    plan += [{"text": "Implementar", "status": "in_progress"}]
    asyncio.run(r.at_safe_point(loop, [], 2))
    assert isinstance(loop._chat_raw, FallbackChat)

    async def roto(m, o):
        raise RuntimeError("cayó")
    loop._chat_raw.primary = roto
    assert asyncio.run(loop._chat_raw([], {})) == "viejo"
    assert loop.model == "pequeno:4b" and "grande:27b" in r.vetoed


@pytest.mark.parametrize("contract", [True, False])
def test_consulta_de_lectura_explica_que_editar_pide_turno_nuevo(tmp_path, contract):
    from app.agent.loop import AgentLoop, ModelReply
    from app.agent.tools import ToolContext, default_registry
    from app.core.workspace import Workspace
    root = tmp_path / "ws"
    root.mkdir()
    ctx = ToolContext(Workspace(root=root.resolve(), versions=False))
    if contract:
        ctx.extra["read_contract"] = True
    replies = [ModelReply(tool_calls=[{"name": "write_file", "arguments": {"path": "a.txt", "content": "x"}}]), ModelReply(content="Vale.")]

    async def chat(msgs, opts):
        return replies.pop(0)
    loop = AgentLoop(default_registry(), chat, ctx, only_tools={"read_file"}, claims_check=False, max_rounds=4)
    res = asyncio.run(loop.run([{"role": "user", "content": "qué es esto"}]))
    evs = res.events or loop.events
    avisos = [e for e in evs if e.get("key") == "write_turn_needed"]
    assert (len(avisos) == 1) is contract and not (root / "a.txt").exists()


def test_salida_aparca_conectores_y_skills_sin_usar_tras_find_tools():
    def sch(n):
        return {"type": "function", "function": {"name": n, "description": n, "parameters": {"type": "object"}}}
    reg = SimpleNamespace(names=lambda mode=None: ["read_file", "write_file", "update_plan", "use_skill", "mcp__crm__buscar"],
                          get=lambda n: SimpleNamespace(read_only=n in ("read_file", "use_skill", "mcp__crm__buscar"),
                                                        external=n.startswith("mcp__")))
    loop = _fake_loop([])
    loop.registry, loop.model, loop._prompt_usuario, loop._tools_active = reg, "pequeno:4b", "resume", set()
    r, _ = _router()
    r._lane = ("salida", "pequeno:4b")
    r._enter_phase(loop, "salida", "compleja", 5)
    out = r.filter_schemas(loop, [sch(n) for n in reg.names()])
    names = [s["function"]["name"] for s in out]
    assert names == ["read_file", "update_plan", "find_tools"]
    assert {s["function"]["name"] for s in loop._tools_deferred} == {"use_skill", "mcp__crm__buscar"}
    assert any(e["type"] == "tool_retired" for e in loop.ev)
    loop._tools_active = {"mcp__crm__buscar"}                                 # lo ya usado no se aparca
    assert "mcp__crm__buscar" in [s["function"]["name"] for s in r.filter_schemas(loop, [sch(n) for n in reg.names()])]
