"""HAR-A12: contrato de pasos — step_id estable, label_key, phase (start|end|error), plan_item; en vivo y en el registro."""
import asyncio

from app.agent.loop import AgentLoop, ModelReply
from app.agent.plan import PlanStore
from _har_a_comun import ToolContext, call, default_registry, guion, run, ws  # noqa: F401


def test_inicio_y_fin_comparten_step_id_y_llevan_contrato(ws, tmp_path):  # noqa: F811  (fixture importada de _har_a_comun)
    ws.write("a.txt", "a")
    store = PlanStore(tmp_path / "p")
    store.set("c", [{"text": "Leer", "status": "in_progress"}, {"text": "Escribir", "status": "pending"}])
    chat = guion(ModelReply(tool_calls=[call("read_file", path="a.txt"), call("read_file", path="no.txt")]), ModelReply(content="fin"))
    eventos = []
    run(AgentLoop(default_registry(), chat, ToolContext(ws), max_rounds=3, on_event=eventos.append, plan_store=store, conv_id="c",
                  run_id="r1"))
    inicios = [e for e in eventos if e["type"] == "tool_start"]
    fines = [e for e in eventos if e["type"] == "tool"]
    assert len(inicios) == len(fines) == 2
    assert {e["step_id"] for e in inicios} == {e["step_id"] for e in fines} == {"r1-s1", "r1-s2"}     # en paralelo: cada uno el suyo
    for e in inicios:
        assert e["phase"] == "start" and e["label_key"] == "agent.step.read_file" and e["plan_item"] == 0 and e["kind"] == "tool"
    por = {e["step_id"]: e for e in fines}
    assert por["r1-s1"]["phase"] == "end" and por["r1-s2"]["phase"] == "error"
    assert por["r1-s1"]["label_args"] == {"target": "a.txt"} and por["r1-s1"]["group_key"] == "read_file:a.txt"


def test_rutas_absolutas_se_muestran_relativas(ws):  # noqa: F811  (fixture importada de _har_a_comun)
    loop = AgentLoop(default_registry(), guion(), ToolContext(ws))
    assert loop._rel(str(ws.root / "src" / "x.py")) == "src/x.py"
    import os
    assert loop._rel(os.path.expanduser("~") + "/fuera/y.txt") == "~/fuera/y.txt"


def test_eventos_que_no_son_pasos_no_llevan_contrato(ws):  # noqa: F811  (fixture importada de _har_a_comun)
    eventos = []
    run(AgentLoop(default_registry(), guion(ModelReply(content="hola")), ToolContext(ws), on_event=eventos.append))
    a = next(e for e in eventos if e["type"] == "assistant")
    assert "step_id" not in a and "phase" not in a


def test_el_registro_de_eventos_lleva_el_step_id():
    class Log:
        def __init__(self):
            self.v = []

        def submit(self, sid, t, payload, **kw):
            self.v.append((t, payload))
    import tempfile
    from pathlib import Path

    from _har_a_comun import make_ws
    w = make_ws(Path(tempfile.mkdtemp()))
    w.write("a.txt", "a")
    log = Log()
    run(AgentLoop(default_registry(), guion(ModelReply(tool_calls=[call("read_file", path="a.txt")]), ModelReply(content="fin")),
                  ToolContext(w), eventlog=log, run_id="r9"))
    tipos = {t: p for t, p in log.v}
    assert tipos["tool_call_started"]["step_id"] == "r9-s1" and tipos["tool_call_started"]["phase"] == "start"
    assert tipos["tool_call_finished"]["step_id"] == "r9-s1" and tipos["tool_call_finished"]["phase"] == "end"
    assert tipos["file_read"]["step_id"] == "r9-s1"
