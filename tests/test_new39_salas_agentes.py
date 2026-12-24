"""NEW-39 — Salas de agentes ensambladas a petición (agent/mas_rooms.py + routes/rooms.py).

Aceptación: una sala se crea, trabaja, cierra y deja trazas; si excede el presupuesto se detiene; cancelar la sala cancela sus tareas.
Los roles se ejecutan con el ejecutor REAL de subagentes del equipo (`TeamRun.child_runner` → `run_subagent` → `AgentLoop`) y un modelo
guionizado; el acuerdo entre agentes no cierra la sala: hace falta la revisión humana.
"""
import asyncio
import json

import pytest

from app.agent.loop import ModelReply


def _hijo(texto):
    return ModelReply(json.dumps({"summary": texto, "citations": ["nota.txt"]}))


def _chat(*textos, lento=None):
    it = iter(textos)

    async def chat(messages, opts):
        if lento is not None:
            await lento.wait()
        return _hijo(next(it))
    return chat


@pytest.fixture
def entorno(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "nota.txt").write_text("dato", encoding="utf-8")
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(ws))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    return tmp_path


def _cliente(monkeypatch, chat):
    from fastapi.testclient import TestClient
    from app import create_app
    from app.routes import rooms as rr
    from app.agent.registry import build_registry
    from app.agent.tools import ToolContext
    from app.core.workspace import Workspace, get_workspace_root

    def runner(request, room, model):
        if not model:
            return None
        return room.team.child_runner(registry=build_registry(), chat=chat, ctx=ToolContext(Workspace(get_workspace_root())),
                                      specs=rr._profiles())
    monkeypatch.setattr(rr, "_runner", runner)
    rr._LIVE.clear()
    return TestClient(create_app())


def test_sala_se_crea_trabaja_cierra_y_deja_traza(entorno, monkeypatch):
    # Los dos agentes «se dan la razón»: aun así la sala queda en revisión hasta que una persona decide.
    cl = _cliente(monkeypatch, _chat("Hallazgo: todo correcto, aprobado", "Verificado y aprobado por consenso"))
    t = cl.get("/api/rooms/templates").json()
    assert "research" in t["templates"] and "explorador" in t["profiles"] and "editor" not in t["profiles"]
    r = cl.post("/api/rooms", json={"template": "research", "goal": "¿Qué dice nota.txt?", "model": "falso", "wait": True})
    assert r.status_code == 200, r.text
    room = r.json()["room"]
    rid = room["id"]
    assert room["status"] == "review" and set(room["results"]) == {"investigador", "verificador"}
    assert {x["status"] for x in room["tasks"]} == {"produced"}           # nada verificado por el acuerdo de los agentes
    assert room["usage"]["calls"] == 2 and room["usage"]["tokens"] > 0
    assert cl.post(f"/api/rooms/{rid}/review", json={"approved": "si"}).status_code == 400
    r = cl.post(f"/api/rooms/{rid}/review", json={"approved": True, "note": "ok"})
    assert r.status_code == 200
    fin = r.json()["room"]
    assert fin["status"] == "closed" and fin["destroyed"] and fin["review"]["integrated"] == ["investigador", "verificador"]
    assert {x["status"] for x in fin["tasks"]} == {"integrated"}
    kinds = [e["kind"] for e in fin["trace"]]
    assert kinds[0] == "created" and "role_produced" in kinds and kinds[-1] == "destroyed"
    datos = entorno / "datos" / "rooms"
    assert (datos / f"{rid}.json").exists() and not (datos / f"{rid}.db").exists()    # destruida: solo queda la traza
    assert cl.get(f"/api/rooms/{rid}").json()["room"]["status"] == "closed"
    assert any(x["id"] == rid for x in cl.get("/api/rooms").json()["rooms"])
    assert cl.post(f"/api/rooms/{rid}/cancel").status_code == 409


def test_sala_excede_presupuesto_y_se_detiene(entorno, monkeypatch):
    cl = _cliente(monkeypatch, _chat("uno", "dos", "tres"))
    r = cl.post("/api/rooms", json={"goal": "tres pasos", "model": "falso", "wait": True, "budget": {"max_calls": 1},
                                    "roles": [{"name": "a", "profile": "explorador", "task": "x"},
                                              {"name": "b", "profile": "lector", "task": "y"},
                                              {"name": "c", "profile": "verificador", "task": "z"}]})
    room = r.json()["room"]
    assert room["status"] == "stopped_budget" and list(room["results"]) == ["a"]
    st = {x["id"].split(":")[1]: x["status"] for x in room["tasks"]}
    assert st == {"a": "cancelled", "b": "cancelled", "c": "cancelled"}
    assert [e for e in room["trace"] if e["kind"] == "status"][-1]["detail"]["exhausted"] == "calls"


def test_cancelar_la_sala_cancela_sus_tareas_en_curso(entorno):
    from app.agent import mas_rooms as mr
    from app.agent import subagents as sa
    from app.agent.registry import build_registry
    from app.agent.tools import ToolContext
    from app.core.workspace import Workspace
    spec = mr.build_spec({"template": "review", "goal": "revisar"}, set(sa.load()))
    room = mr.Room(spec, directory=entorno / "salas")
    lento = asyncio.Event()
    run = room.team.child_runner(registry=build_registry(), chat=_chat("a", "b", lento=lento),
                                 ctx=ToolContext(Workspace(entorno / "ws")), specs=sa.load())

    async def go():
        room.task = asyncio.ensure_future(room.work(run))
        await asyncio.sleep(0.1)
        assert room.state["status"] == "working"
        room.cancel(reason="user")
        with pytest.raises(asyncio.CancelledError):
            await room.task
    asyncio.run(go())
    assert room.state["status"] == "cancelled" and room.state["results"] == {}
    assert {t["status"] for t in room.tasks()} == {"cancelled"}
    assert room.state["destroyed"] and not (entorno / "salas" / f"{room.id}.db").exists()


def test_peticiones_invalidas_y_sin_modelo(entorno, monkeypatch):
    cl = _cliente(monkeypatch, _chat())
    assert cl.post("/api/rooms", json={"template": "research"}).json()["error_key"] == "err.room_goal_required"
    assert cl.post("/api/rooms", json={"template": "nada", "goal": "x"}).json()["error_key"] == "err.room_unknown_template"
    r = cl.post("/api/rooms", json={"goal": "x", "roles": [{"name": "e", "profile": "editor"}], "model": "m"})
    assert r.json()["error_key"] == "err.room_unknown_profile"                  # los perfiles que escriben no entran en salas Lite
    assert cl.post("/api/rooms", json={"goal": "x", "template": "review"}).json()["error_key"] == "err.room_model_required"
    assert cl.get("/api/rooms/room-noexiste").status_code == 404
    assert cl.post("/api/rooms/room-noexiste/review", json={"approved": True}).status_code == 404


def test_rechazo_humano_no_integra(entorno, monkeypatch):
    cl = _cliente(monkeypatch, _chat("x", "y"))
    rid = cl.post("/api/rooms", json={"template": "review", "goal": "g", "model": "m", "wait": True}).json()["room"]["id"]
    fin = cl.post(f"/api/rooms/{rid}/review", json={"approved": False}).json()["room"]
    assert fin["status"] == "rejected" and {t["status"] for t in fin["tasks"]} == {"cancelled"}


def test_claves_de_error_en_los_seis_idiomas():
    import re
    from pathlib import Path
    raiz = Path(__file__).resolve().parents[1]
    src = (raiz / "backend/app/agent/mas_rooms.py").read_text(encoding="utf-8") + \
        (raiz / "backend/app/routes/rooms.py").read_text(encoding="utf-8")
    claves = {"err." + k for k in re.findall(r'"(room_[a-z_]+)"', src)}
    ui = (raiz / "frontend/src/components/RoomsPanel.jsx").read_text(encoding="utf-8")
    claves |= set(re.findall(r"t\('(room\.[a-z_]+)'\)", ui))
    assert len(claves) > 10
    for lang in ("es", "en", "ca", "fr", "de", "zh"):
        txt = (raiz / f"frontend/src/i18n/{lang}.js").read_text(encoding="utf-8")
        for k in claves:
            assert f"'{k}'" in txt, (lang, k)
