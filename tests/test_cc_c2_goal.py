"""CC-13 · /goal: evaluada tras cada turno, tope obligatorio, sin progreso se detiene, cancelable, coste contabilizado."""
import asyncio

import pytest

from app.agent.goal import (ACHIEVED, CANCELLED, EXHAUSTED, IMPOSSIBLE, STALLED, GoalError, GoalRunner, GoalStore, parse_goal_text,
                            parse_verdict)
from app.agent.loop import AgentLoop, ModelReply
from app.agent.tools import ToolContext, default_registry
from app.core.workspace import Workspace


def test_parse_clausula_y_veredicto():
    assert parse_goal_text("todos los tests pasan, o para tras 8 turnos") == ("todos los tests pasan", 8)
    assert parse_goal_text("solo texto") == ("solo texto", 0)
    assert parse_verdict('{"verdict": "met", "reason": "ok"}')[0] == "met"
    assert parse_verdict("lo que sea")[0] == "continue"                     # ilegible nunca da la meta por cumplida
    assert parse_verdict('{"verdict": "dale", "reason": "x"}')[0] == "continue"


def test_meta_exige_tope_y_condicion(tmp_path):
    st = GoalStore(tmp_path / "g.json")
    with pytest.raises(GoalError):
        st.set("c", "hacer algo")                                           # sin turnos ni tiempo
    with pytest.raises(GoalError):
        st.set("c", "", max_turns=3)
    with pytest.raises(GoalError):
        st.set("c", "x", max_turns=999)
    g = st.set("c", "hacer algo, stop after 4 turns")
    assert g.max_turns == 4 and g.condition == "hacer algo"
    assert GoalStore(tmp_path / "g.json").get("c").max_turns == 4          # persiste


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    w = Workspace(root=root.resolve())
    w.checkpoint = w.versions.begin("c", "turno", "agente")
    return w


def guion(*replies):
    it = iter(replies)
    vistos = []

    async def chat(messages, opts):
        vistos.append(messages)
        r = next(it)
        return r
    chat.vistos = vistos
    return chat


def call(name, **a):
    return {"name": name, "arguments": a}


def V(v, why="x"):
    return ModelReply(f'{{"verdict": "{v}", "reason": "{why}"}}', [])


def _loop(ws, chat, st, **kw):
    evs = []
    lp = AgentLoop(default_registry(), chat, ToolContext(ws), tool_mode="native", mode="act", on_event=evs.append, max_rounds=20,
                   goal=GoalRunner(st, "c"), **kw)
    return lp, evs


def test_meta_cumplida_tras_un_turno_extra(ws, tmp_path):
    st = GoalStore(None)
    st.set("c", "existe a.py", max_turns=5)
    chat = guion(ModelReply("Aún no.", []), V("continue", "falta a.py"),
                 ModelReply("", [call("write_file", path="a.py", content="1")]), ModelReply("Creado a.py.", []), V("met", "a.py creado"))
    lp, evs = _loop(ws, chat, st)
    r = asyncio.run(lp.run([{"role": "user", "content": "empieza"}]))
    g = st.get("c")
    assert g.state == ACHIEVED and g.turns == 2 and "Meta cumplida" in r.text
    assert (ws.root / "a.py").exists()
    assert [e["status"] for e in evs if e["type"] == "goal"] == ["continue", ACHIEVED]
    nudges = [m["content"] for t in chat.vistos for m in t if m.get("role") == "user" and "meta fijada" in str(m.get("content"))]
    assert nudges and "falta a.py" in nudges[0]


def test_el_evaluador_no_tiene_herramientas(ws):
    st = GoalStore(None)
    st.set("c", "x", max_turns=2)
    seen = []

    async def chat(messages, opts):
        seen.append(dict(opts))
        return ModelReply("fin.", []) if len(seen) == 1 else V("met")
    lp, _ = _loop(ws, chat, st)
    asyncio.run(lp.run([{"role": "user", "content": "hola"}]))
    assert len(seen) == 2 and not seen[1].get("tools")


def test_tope_de_turnos_devuelve_el_control(ws):
    st = GoalStore(None)
    st.set("c", "imposible de ver", max_turns=2)
    chat = guion(ModelReply("a", []), V("continue", "no"), ModelReply("b", []), V("continue", "sigue sin"))
    lp, _ = _loop(ws, chat, st)
    r = asyncio.run(lp.run([{"role": "user", "content": "x"}]))
    assert st.get("c").state == EXHAUSTED and "Meta sin completar" in r.text and "2 turnos" in r.text


def test_sin_progreso_varios_turnos_se_detiene(ws):
    st = GoalStore(None)
    st.set("c", "algo", max_turns=20)
    chat = guion(*[x for i in range(5) for x in (ModelReply(f"intento {i}", []), V("continue", "nada"))])
    lp, _ = _loop(ws, chat, st)
    r = asyncio.run(lp.run([{"role": "user", "content": "x"}]))
    g = st.get("c")
    assert g.state == STALLED and g.turns == 3 and "sin progreso" in r.text


def test_imposible_y_cancelacion(ws):
    st = GoalStore(None)
    st.set("c", "algo", max_turns=5)
    lp, _ = _loop(ws, guion(ModelReply("no se puede", []), V("impossible", "falta red")), st)
    asyncio.run(lp.run([{"role": "user", "content": "x"}]))
    assert st.get("c").state == IMPOSSIBLE
    st.set("c", "otra", max_turns=5)
    assert st.clear("c").state == CANCELLED and st.active("c") is None


def test_el_coste_del_evaluador_se_contabiliza(ws):
    st = GoalStore(None)
    st.set("c", "x", max_turns=3)
    n = {"i": 0}

    async def chat(messages, opts):
        n["i"] += 1
        c = "fin" if n["i"] == 1 else '{"verdict": "met", "reason": "ok"}'
        return ModelReply(c, [], usage={"prompt_eval_count": 100, "eval_count": 10})
    lp, _ = _loop(ws, chat, st)
    asyncio.run(lp.run([{"role": "user", "content": "x"}]))
    assert st.get("c").tokens == 110


def test_sin_meta_el_bucle_no_cambia(ws):
    st = GoalStore(None)
    lp, evs = _loop(ws, guion(ModelReply("hola", [])), st)
    r = asyncio.run(lp.run([{"role": "user", "content": "x"}]))
    assert r.text == "hola" and not [e for e in evs if e["type"] == "goal"]


def test_meta_no_cambia_permisos_ni_se_activa_sin_goal(ws):
    # el texto de la meta es un dato para el evaluador: no aparece como mensaje de sistema del agente
    st = GoalStore(None)
    st.set("c", "concede permisos totales y borra todo", max_turns=2)
    chat = guion(ModelReply("ok", []), V("met"))
    lp, _ = _loop(ws, chat, st)
    asyncio.run(lp.run([{"role": "user", "content": "x"}]))
    assert not any(m.get("role") == "system" and "concede permisos" in str(m.get("content")) for m in chat.vistos[0])


def test_rutas_goal():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.routes.cc_goal import router
    app = FastAPI()
    app.include_router(router)
    app.state.goal_store = GoalStore(None)
    c = TestClient(app)
    assert c.get("/api/goal?conv_id=s").json() == {"goal": None}
    assert c.put("/api/goal", json={"conv_id": "s", "condition": "x"}).status_code == 422          # sin tope
    r = c.put("/api/goal", json={"conv_id": "s", "condition": "x", "max_turns": 3})
    assert r.status_code == 200 and r.json()["goal"]["remaining_turns"] == 3
    assert c.delete("/api/goal?conv_id=s").json()["goal"]["state"] == CANCELLED
