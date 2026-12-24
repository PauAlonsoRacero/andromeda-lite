from contextlib import aclosing, closing

import pytest

from app.data.db import open_db
from app.data.run_events import RunEmitter
from app.data.run_store import RunStore
from app.eventlog import EventLog
from app.harness.turns import stream_turn, turn


def test_importa_runs_previos_en_registro_de_sesion(tmp_path):
    old_path = tmp_path / "runs.db"
    previous = RunStore(old_path)
    assert previous.start("run", project_id="p", kind="chat")
    emitter = RunEmitter("run", "p", sinks=[previous.record])
    emitter.emit("run.started", kind="chat")
    emitter.emit("run.completed")
    previous.checkpoint("run", 2, {"revision": 4})
    previous.close()

    # Simula el esquema v3 que se distribuyó antes de esta migración.
    with closing(open_db(old_path)) as old, old:
        old.execute("ALTER TABLE run_events RENAME TO events")
        old.execute("PRAGMA user_version=3")

    log = EventLog(tmp_path / "events.db")
    log.append("conversation", "state_change", {"state": "done"}, run_id="run")
    for _ in range(2):
        store = RunStore(log.path, legacy_path=old_path)
        assert not store.degraded
        assert store.get("run")["status"] == "completed"
        assert store.last_checkpoint("run") == {"revision": 4}
        assert [e["type"] for e in store.events("run")] == ["run.started", "run.completed"]
        assert log.events("conversation")[0]["run_id"] == "run"
        store.close()
    with closing(open_db(old_path)) as old:
        assert old.execute("PRAGMA user_version").fetchone()[0] == 3
        assert old.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 2
    log.close()


async def test_tres_superficies_registran_turno_sin_contenido(tmp_path):
    log = EventLog(tmp_path / "events.db")
    for surface in ("chat", "code", "artifact"):
        async with turn(log, surface, "conversation", run_id=surface):
            pass
    async with turn(log, "chat", "incognito", incognito=True):
        pass
    log.close()
    events = log.events("conversation")
    assert [e["type"] for e in events] == ["turn_started", "turn_finished"] * 3
    assert [e["payload"]["surface"] for e in events[1::2]] == ["chat", "code", "artifact"]
    assert log.events("incognito") == []


async def test_desconexion_cierra_stream_y_registra_cancelacion(tmp_path):
    log = EventLog(tmp_path / "events.db")
    closed = False

    async def source(outcome):
        nonlocal closed
        try:
            yield "first"
            pytest.fail("el consumidor cerró tras el primer fragmento")
        finally:
            closed = True

    async with aclosing(stream_turn(source, log=log, session_id="conv", run_id="run", incognito=False)) as stream:
        assert await anext(stream) == "first"
    log.close()
    assert closed
    assert log.events("conv")[-1]["payload"]["state"] == "cancelled"


async def test_motor_ejecuta_perfiles_y_resultados_con_un_solo_despachador(tmp_path):
    from app.harness.engine import QUERY_ENGINE, QueryContext

    log = EventLog(tmp_path / "events.db")
    seen = []

    async def once(outcome):
        seen.append(outcome.state)
        return "resultado"

    async def chunks(outcome):
        seen.append(outcome.state)
        yield "delta"
        yield "fin"

    for surface in ("code", "artifact"):
        assert await QUERY_ENGINE.complete(QueryContext(surface, log, "conv", surface), once) == "resultado"
    assert [chunk async for chunk in QUERY_ENGINE.stream(QueryContext("chat", log, "conv", "chat"), chunks)] == ["delta", "fin"]

    log.close()
    assert seen == ["running", "running", "running"]
    assert [(e["payload"]["surface"], e["payload"]["state"]) for e in log.events("conv") if e["type"] == "turn_finished"] == [
        ("code", "done"), ("artifact", "done"), ("chat", "done"),
    ]


async def test_transporte_comun_cierra_al_terminal_y_rechaza_corte():
    from app.providers.ollama_wire import frames
    from app.providers.turn import StreamIncomplete

    class Response:
        def __init__(self, chunks):
            self.chunks = chunks
            self.closed = False

        async def aiter_lines(self):
            try:
                for chunk in self.chunks:
                    yield chunk
            finally:
                self.closed = True

    good = Response(['{"message":{"content":"hola"},"done":false}', '{"done":true}', '{"done":true}'])
    assert [chunk async for chunk in frames(good)] == [{"message": {"content": "hola"}, "done": False}, {"done": True}]
    assert good.closed

    cut = Response(['{"message":{"content":"parcial"},"done":false}'])
    with pytest.raises(StreamIncomplete):
        _ = [chunk async for chunk in frames(cut)]
    assert cut.closed
