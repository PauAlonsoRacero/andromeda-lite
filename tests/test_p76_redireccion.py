"""P76 — redirección de ejecución y cola de mensajes."""
import asyncio
import inspect

import pytest

from app.core import permissions as perm
from app.core.runs.mailbox import Mailbox, MailboxError


def test_semanticas_separadas_y_orden(tmp_path):
    ev = []
    mb = Mailbox("r1", tmp_path / "mb.json", emit=lambda k, p: ev.append(p["detail"]))
    mb.post("add_context", "el archivo es utf-16")
    mb.post("enqueue_task", "después, genera el informe")
    mb.post("pause")
    assert [m["kind"] for m in mb.pending()] == ["add_context", "enqueue_task", "pause"]
    d = mb.drain()
    assert d["messages"] == ["[Contexto adicional del usuario] el archivo es utf-16"] and d["next_tasks"] == ["después, genera el informe"]
    assert d["paused"] and d["revision"] == 3 and len(ev) == 3 and mb.confirmation()[0] == "rev 1: add_context aplicado"
    mb.post("resume")
    assert mb.drain()["paused"] is False


def test_dos_redirecciones_simultaneas_se_aplican_en_orden_sin_perderse(tmp_path):
    import threading
    mb = Mailbox("r", tmp_path / "mb.json")
    hilos = [threading.Thread(target=mb.post, args=("add_context", f"m{i}")) for i in range(20)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()
    d = mb.drain()
    assert len(d["messages"]) == 20 and d["revision"] == 20


def test_mensaje_de_otra_ejecucion_se_rechaza(tmp_path):
    mb = Mailbox("r1", tmp_path / "mb.json")
    with pytest.raises(MailboxError):
        mb.post("cancel", run_id="r0")
    assert mb.pending() == [] and not mb.cancelled


def test_cambio_de_objetivo_invalida_aprobacion_y_contexto_no(tmp_path, monkeypatch):
    st = perm.ApprovalStore()
    st.request("d1", {"tool": "write_file"})
    st.approve("d1")
    monkeypatch.setattr(perm, "APPROVALS", st)
    from app.agent.loop import AgentLoop
    inv = []
    mb = Mailbox("r", tmp_path / "mb.json")
    mb.post("add_context", "x")
    mb.drain(invalidate_approvals=lambda: inv.append(1))
    assert inv == []                                                   # añadir contexto no toca aprobaciones
    mb.post("change_goal", "mejor bórralo")
    mb.drain(invalidate_approvals=AgentLoop._invalidate_approvals.__get__(object()))
    assert st.consume("d1") is False                                   # la aprobación previa ya no vale


def test_reinicio_con_cola_persistida_y_duplicados(tmp_path):
    p = tmp_path / "mb.json"
    mb = Mailbox("r", p)
    m = mb.post("add_context", "a", msg_id="fijo")
    mb.post("add_context", "a", msg_id="fijo")                         # reenvío del cliente
    mb2 = Mailbox("r", p)                                               # reinicio
    assert [x["id"] for x in mb2.pending()] == ["fijo"] and mb2.post("add_context", "a", msg_id="fijo")["id"] == m["id"]
    assert len(mb2.drain()["messages"]) == 1
    assert Mailbox("otro", p).pending() == []                           # la cola es de SU run


def test_inspeccion_y_borrado_preservan_cancel(tmp_path):
    mb = Mailbox("r", tmp_path / "mb.json")
    a = mb.post("add_context", "a")
    c = mb.post("cancel")
    assert mb.remove(a["id"]) and not mb.remove(c["id"])               # cancelar no se puede «desencolar»
    assert [m["kind"] for m in mb.pending()] == ["cancel"]


def test_bucle_aplica_en_punto_seguro_tras_herramienta_no_cancelable(tmp_path):
    """La herramienta en curso termina; el cambio se aplica en la ronda siguiente, se registra que esperó y no se repite."""
    from app.agent.loop import AgentLoop
    import app.agent.loop as L
    src = inspect.getsource(L)
    i = src.index("messages = await self._safe_point(messages, rnd)")
    assert i < src.index("motivo = self._limit_reached()", i) and "for rnd in range(1, self.max_rounds + 1 + (3 if promote else 0)):" in src[i - 450:i]
    mb = Mailbox("r", tmp_path / "mb.json")
    loop = AgentLoop.__new__(AgentLoop)
    loop.mailbox, loop._last_tool = mb, "run_command"
    from app.agent.loop import CancelFlag
    loop.cancel = CancelFlag()
    loop._emit = lambda **event: None
    mb.post("add_context", "ojo con el encoding")
    msgs = asyncio.run(loop._safe_point([{"role": "user", "content": "u"}], rnd=2))
    assert msgs[-1]["content"].startswith("[Contexto adicional") and mb.applied[0]["delayed_by"] == "run_command"
    assert "esperó a run_command" in mb.confirmation()[0]
    mb.post("cancel")
    asyncio.run(loop._safe_point(msgs, rnd=3))
    assert loop.cancel.is_set()


def test_rutas_de_mensajes(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    app = create_app()
    h = {"Authorization": f"Bearer {app.state.session_token}"}
    with TestClient(app) as c:
        app.state.run_store.start("run-x", project_id=None, kind="agent")      # AME-027: el run debe existir para recibir mensajes
        r = c.post("/api/runs/run-x/messages", json={"kind": "add_context", "text": "hola", "run_id": "run-y"}, headers=h)
        assert r.status_code == 400
        r = c.post("/api/runs/run-x/messages", json={"kind": "add_context", "text": "hola"}, headers=h)
        mid = r.json()["message"]["id"]
        assert c.get("/api/runs/run-x/messages", headers=h).json()["pending"][0]["id"] == mid
        assert c.delete(f"/api/runs/run-x/messages/{mid}", headers=h).json()["removed"] is True
        assert c.post("/api/runs/../x/messages", json={"kind": "cancel"}, headers=h).status_code in (404, 400)
