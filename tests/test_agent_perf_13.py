"""1.3 — el agente ejecuta lecturas independientes a la vez, reutiliza lecturas idénticas y carga skills bajo demanda."""
import asyncio
import threading
import time

import pytest

from app.agent.loop import AgentLoop, ModelReply
from app.agent.skill_tools import register_skill_tools
from app.agent.tools import Tool, ToolContext, ToolRegistry, _obj, _str
from app.core.workspace import Workspace


def call(name, **a):
    return {"name": name, "arguments": a}


def guion(*replies):
    it = iter(replies)

    async def chat(messages, opts):
        return next(it)
    return chat


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    w = Workspace(root=root.resolve())
    w.checkpoint = w.versions.begin("c", "t", "agente")
    return w


def registro(log, delay=0.0):
    reg = ToolRegistry()

    def lento(ctx, a):
        log.append(("start", a["q"], threading.get_ident()))
        time.sleep(delay)
        log.append(("end", a["q"]))
        return f"res:{a['q']}"

    def escribe(ctx, a):
        log.append(("write", a["q"]))
        return "ok"
    reg.register(Tool("look", "Mira algo", _obj({"q": _str("q")}, ["q"]), lento, read_only=True))
    reg.register(Tool("put", "Escribe algo", _obj({"q": _str("q")}, ["q"]), escribe))
    return reg


def run(loop, msgs=None):
    return asyncio.run(loop.run(msgs or [{"role": "user", "content": "hola"}]))


def test_lecturas_independientes_se_ejecutan_a_la_vez(ws):
    log = []
    loop = AgentLoop(registro(log, 0.3), guion(ModelReply(tool_calls=[call("look", q="a"), call("look", q="b"), call("look", q="c")]),
                                               ModelReply(content="listo")), ToolContext(workspace=ws))
    t = time.monotonic()
    r = run(loop)
    dt = time.monotonic() - t
    assert r.text == "listo"
    assert dt < 0.75, f"secuencial habría tardado ≥0,9 s; tardó {dt:.2f}"
    starts = [e for e in log if e[0] == "start"]
    assert len({e[2] for e in starts}) == 3                      # tres hilos distintos
    ends = [i for i, e in enumerate(log) if e[0] == "end"]
    assert min(ends) > max(i for i, e in enumerate(log) if e[0] == "start") - 1   # todas empezaron antes de que la primera acabara


def test_el_orden_de_los_resultados_se_conserva(ws):
    log = []
    seen = {}

    async def chat(messages, opts):
        if "n" not in seen:
            seen["n"] = 1
            return ModelReply(tool_calls=[call("look", q="uno"), call("look", q="dos"), call("look", q="tres")])
        seen["tools"] = [m["content"] for m in messages if m.get("role") == "tool"]
        return ModelReply(content="fin")
    run(AgentLoop(registro(log, 0.05), chat, ToolContext(workspace=ws)))
    assert seen["tools"] == ["res:uno", "res:dos", "res:tres"]


def test_una_escritura_no_se_paraleliza_y_separa_los_lotes(ws):
    log = []
    loop = AgentLoop(registro(log, 0.05), guion(ModelReply(tool_calls=[call("look", q="a"), call("put", q="w"), call("look", q="b")]),
                                                ModelReply(content="ok")), ToolContext(workspace=ws))
    run(loop)
    orden = [(e[0], e[1]) for e in log]
    assert orden.index(("end", "a")) < orden.index(("write", "w")) < orden.index(("start", "b"))


def test_lectura_repetida_no_se_vuelve_a_ejecutar(ws):
    log = []
    loop = AgentLoop(registro(log), guion(ModelReply(tool_calls=[call("look", q="x")]),
                                          ModelReply(tool_calls=[call("look", q="x")]),           # idéntica: de caché
                                          ModelReply(content="fin")), ToolContext(workspace=ws))
    r = run(loop)
    assert r.text == "fin"
    assert len([e for e in log if e[0] == "start"]) == 1
    assert len([e for e in r.events if e.get("type") == "tool" and e.get("cached")]) == 1


def test_escribir_invalida_las_lecturas_guardadas(ws):
    log = []
    loop = AgentLoop(registro(log), guion(ModelReply(tool_calls=[call("look", q="x")]),
                                          ModelReply(tool_calls=[call("put", q="w")]),
                                          ModelReply(tool_calls=[call("look", q="x")]),           # tras escribir: se ejecuta de nuevo
                                          ModelReply(content="fin")), ToolContext(workspace=ws))
    r = run(loop)
    assert r.text == "fin"
    assert len([e for e in log if e[0] == "start"]) == 2
    assert not [e for e in r.events if e.get("cached")]


def test_la_cache_no_oculta_el_bucle(ws):
    """Tres llamadas idénticas siguen parando por el detector de bucles aunque las dos últimas vengan de caché."""
    log = []
    loop = AgentLoop(registro(log), guion(*[ModelReply(tool_calls=[call("look", q="x")]) for _ in range(12)]), ToolContext(workspace=ws))
    loop._replanned = True                                  # 15.1 concede UNA replanificación; aquí ya está gastada: parada inmediata como antes
    r = run(loop)
    assert r.stop_reason == "loop"


class FakeSkills:
    def __init__(self):
        from types import SimpleNamespace
        self.skills = {"pdf": SimpleNamespace(id="pdf", name="PDF", body="Pasos para PDF\n" * 3)}

    def get(self, i):
        return self.skills.get(i)

    def body_for(self, sk, max_tokens=5000):
        return sk.body, ""


def test_use_skill_devuelve_el_cuerpo_y_explica_los_errores(ws):
    reg = ToolRegistry()
    register_skill_tools(reg)
    ctx = ToolContext(workspace=ws, extra={"skill_registry": FakeSkills()})
    assert reg.get("use_skill").read_only
    assert "Pasos para PDF" in reg.call("use_skill", {"name": "/PDF"}, ctx)
    from app.agent.tools import ToolError
    with pytest.raises(ToolError, match="Disponibles: pdf"):
        reg.call("use_skill", {"name": "nada"}, ctx)
    with pytest.raises(ToolError, match="no hay skills"):
        reg.call("use_skill", {"name": "pdf"}, ToolContext(workspace=ws))
