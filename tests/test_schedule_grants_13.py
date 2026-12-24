"""Tareas programadas con herramientas: concesión con caducidad (1.3)."""
import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from app.agent.loop import ModelReply
from app.core.schedule_agent import GrantEngine, grant_active, make_agent_runner
from app.core.schedules import ScheduleError, ScheduleStore, validate

NOW = datetime(2026, 10, 20, 10, 0)


def _task(**kw):
    base = {"title": "t", "prompt": "haz algo", "kind": "interval", "every_min": 30, "tools": "act"}
    return {**base, **kw}


@pytest.fixture
def store(tmp_path):
    return ScheduleStore(tmp_path / "s.db")


def test_tools_valida_y_por_defecto_none(store):
    assert validate(_task(tools=None))["tools"] == "none"
    with pytest.raises(ScheduleError):
        validate(_task(tools="root"))
    assert store.create({k: v for k, v in _task().items() if k != "tools"}, NOW)["tools"] == "none"


def test_migracion_de_base_antigua(tmp_path):
    import sqlite3
    db = tmp_path / "old.db"
    c = sqlite3.connect(db)
    c.execute("""CREATE TABLE schedules(id TEXT PRIMARY KEY, title TEXT NOT NULL, prompt TEXT NOT NULL, kind TEXT NOT NULL, at TEXT,
        days TEXT NOT NULL DEFAULT '[]', every_min INTEGER, enabled INTEGER NOT NULL DEFAULT 1, model TEXT,
        next_run TEXT, last_run TEXT, last_status TEXT, last_output TEXT, last_ms INTEGER, created_at TEXT NOT NULL)""")
    c.execute("INSERT INTO schedules(id,title,prompt,kind,every_min,created_at) VALUES('a','t','p','interval',30,'2026-01-01')")
    c.commit(); c.close()
    t = ScheduleStore(db).get("a")
    assert t["tools"] == "none" and t["grant_until"] is None


def test_conceder_solo_con_act_y_con_limites(store):
    t = store.create(_task(tools="read"), NOW)
    with pytest.raises(ScheduleError):
        store.grant(t["id"], 60, NOW)
    t = store.create(_task(), NOW)
    for malo in (0, 4, 24 * 60 + 1, "60", True, None):
        with pytest.raises(ScheduleError):
            store.grant(t["id"], malo, NOW)
    g = store.grant(t["id"], 60, NOW)
    assert datetime.fromisoformat(g["grant_until"]) == NOW + timedelta(hours=1)
    assert store.grant("nope", 60, NOW) is None
    assert store.revoke(t["id"])["grant_until"] is None


def test_editar_revoca_la_concesion(store):
    t = store.create(_task(), NOW)
    store.grant(t["id"], 60, NOW)
    assert store.update(t["id"], {"title": "otro nombre"}, NOW)["grant_until"] is not None     # cambio inocuo: se conserva
    assert store.update(t["id"], {"prompt": "borra todo"}, NOW)["grant_until"] is None
    store.grant(t["id"], 60, NOW)
    assert store.update(t["id"], {"tools": "read"}, NOW)["grant_until"] is None


def test_grant_active():
    t = {"tools": "act", "grant_until": (NOW + timedelta(minutes=5)).isoformat()}
    assert grant_active(t, NOW) and not grant_active(t, NOW + timedelta(minutes=5))
    assert not grant_active({**t, "tools": "read"}, NOW) and not grant_active({"tools": "act"}, NOW)


# ── motor de permisos ───────────────────────────────────────────────────────
def _engine(tmp_path, until, clock):
    from app.agent.registry import build_registry
    from app.core.workspace import Workspace
    reg = build_registry(web=False, memory=False)
    ws = Workspace(root=tmp_path)
    return GrantEngine(reg, ws, grant_until=until, clock=clock), reg


def test_motor_con_concesion_escribe_pero_no_borra(tmp_path):
    e, reg = _engine(tmp_path, NOW + timedelta(hours=1), lambda: NOW)
    assert "run_command" not in reg.names("act")
    assert e.decide("write_file", {"path": "n.txt", "content": "x"}).action == "allow"
    assert e.decide("read_file", {"path": "n.txt"}).action == "allow"
    assert e.decide("delete", {"path": "n.txt"}).action == "deny"
    (tmp_path / "e.txt").write_text("a")
    assert e.decide("write_file", {"path": "e.txt", "content": "b"}).action == "allow"   # accept_edits
    assert e.decide("write_file", {"path": "../fuera.txt", "content": "b"}).action == "deny"   # «ask» → deny


def test_motor_caduca_a_mitad_de_tarea(tmp_path):
    reloj = {"t": NOW}
    e, _ = _engine(tmp_path, NOW + timedelta(minutes=10), lambda: reloj["t"])
    assert e.decide("write_file", {"path": "a.txt", "content": "1"}).action == "allow"
    reloj["t"] = NOW + timedelta(minutes=10)                       # justo en el instante de caducidad
    d = e.decide("write_file", {"path": "b.txt", "content": "2"})
    assert d.action == "deny" and "caducado" in d.reason
    assert e.decide("read_file", {"path": "a.txt"}).action == "allow"      # la lectura sigue


def test_motor_sin_concesion_nada_con_efectos(tmp_path):
    e, _ = _engine(tmp_path, None, lambda: NOW)
    assert e.decide("write_file", {"path": "a.txt", "content": "1"}).action == "deny"
    assert e.decide("create_dir", {"path": "d"}).action == "deny" if e.registry.get("create_dir") else True


# ── runner completo con un modelo guionizado ────────────────────────────────
def _app(monkeypatch, tmp_path, guion):
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path))
    import app.agent.capabilities as capmod
    import app.agent.ollama_chat as oc

    async def caps(*_a, **_k):
        return SimpleNamespace(tool_mode="native")
    it = iter(guion)

    def fake_chat(*_a, **_k):
        async def chat(_m, _o):
            return next(it)
        return chat
    monkeypatch.setattr(capmod, "model_capabilities", caps)
    monkeypatch.setattr(oc, "make_chat", fake_chat)
    reg = SimpleNamespace(available_models=["m"], orchestrator_model="m")
    return SimpleNamespace(state=SimpleNamespace(registry=reg, settings=SimpleNamespace(ollama_base_url="http://x")))


def _call(name, **a):
    return {"name": name, "arguments": a}


def test_runner_con_concesion_escribe(tmp_path, monkeypatch):
    app = _app(monkeypatch, tmp_path, [ModelReply("", [_call("write_file", path="informe.md", content="hola")]), ModelReply("Hecho.")])
    run = make_agent_runner(app, clock=lambda: NOW)
    task = {"id": "x1", "prompt": "crea informe", "tools": "act", "grant_until": (NOW + timedelta(hours=1)).isoformat()}
    out = asyncio.run(run(task))
    assert (tmp_path / "informe.md").read_text() == "hola" and out.startswith("Hecho.")


def test_runner_sin_concesion_no_escribe_y_lo_dice(tmp_path, monkeypatch):
    app = _app(monkeypatch, tmp_path, [ModelReply("", [_call("write_file", path="informe.md", content="hola")]), ModelReply("No pude.")])
    run = make_agent_runner(app, clock=lambda: NOW)
    out = asyncio.run(run({"id": "x2", "prompt": "crea informe", "tools": "act", "grant_until": None}))
    assert not (tmp_path / "informe.md").exists()
    assert "Sin concesión vigente" in out and "write_file" in out


def test_runner_concesion_caducada_no_escribe(tmp_path, monkeypatch):
    app = _app(monkeypatch, tmp_path, [ModelReply("", [_call("write_file", path="i.md", content="x")]), ModelReply("fin")])
    run = make_agent_runner(app, clock=lambda: NOW)
    out = asyncio.run(run({"id": "x3", "prompt": "p", "tools": "act", "grant_until": (NOW - timedelta(minutes=1)).isoformat()}))
    assert not (tmp_path / "i.md").exists() and "Sin concesión vigente" in out


def test_runner_read_nunca_escribe_aunque_haya_grant(tmp_path, monkeypatch):
    app = _app(monkeypatch, tmp_path, [ModelReply("", [_call("write_file", path="i.md", content="x")]), ModelReply("fin")])
    run = make_agent_runner(app, clock=lambda: NOW)
    asyncio.run(run({"id": "x4", "prompt": "p", "tools": "read", "grant_until": (NOW + timedelta(hours=1)).isoformat()}))
    assert not (tmp_path / "i.md").exists()


def test_runner_no_ofrece_run_command_ni_web(tmp_path, monkeypatch):
    seen = {}
    app = _app(monkeypatch, tmp_path, [ModelReply("fin")])
    import app.agent.loop as lp
    orig = lp.AgentLoop.__init__

    def spy(self, registry, *a, **k):
        seen["names"] = set(registry.names("act"))
        orig(self, registry, *a, **k)
    monkeypatch.setattr(lp.AgentLoop, "__init__", spy)
    asyncio.run(make_agent_runner(app, clock=lambda: NOW)({"id": "x5", "prompt": "p", "tools": "act", "grant_until": None}))
    assert "run_command" not in seen["names"] and "fetch_url" not in seen["names"] and "web_search" not in seen["names"]


# ── HTTP ────────────────────────────────────────────────────────────────────
def test_http_conceder_y_revocar(tmp_path, monkeypatch):
    from tests.test_desktop_path import _client
    with _client(tmp_path, monkeypatch) as c:
        t = c.post("/api/schedules", json=_task()).json()
        assert t["tools"] == "act" and t["grant_until"] is None
        assert c.post(f"/api/schedules/{t['id']}/grant", json={"minutes": 1}).status_code == 400
        g = c.post(f"/api/schedules/{t['id']}/grant", json={"minutes": 60}).json()
        assert g["grant_until"]
        assert c.delete(f"/api/schedules/{t['id']}/grant").json()["grant_until"] is None
        assert c.post("/api/schedules/nope/grant", json={"minutes": 60}).status_code == 404
        assert c.post(f"/api/schedules/{t['id']}/grant", json={"minutes": 60},
                      headers={"X-Andromeda-Token": ""}).status_code in (401, 403)
