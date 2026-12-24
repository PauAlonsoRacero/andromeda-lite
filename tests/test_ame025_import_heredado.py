"""AME-025: /api/backup/import (JSON 1.1) valida todo antes de escribir, fija el origen, respeta solo-lectura y es idempotente."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routes import backup as B


class Mem:
    def __init__(self):
        self.hechos, self.llamadas = [], []

    async def list_all(self, **kw):
        return [{"content": c} for c in self.hechos]

    async def add_fact(self, text, **kw):
        self.llamadas.append((text, kw))
        self.hechos.append(text)
        return "id"


class Chats:
    def __init__(self):
        self.convs = {}

    def list_conversations(self):
        return [{"id": i} for i in self.convs]

    def upsert_conversation(self, c):
        self.convs[c["id"]] = c
        return True


@pytest.fixture
def cli():
    app = FastAPI()
    app.state.memory_store, app.state.chat_store, app.state.read_only_reason = Mem(), Chats(), None
    app.include_router(B.router)
    c = TestClient(app)
    c.app_ = app
    return c


def test_origen_del_payload_se_ignora(cli):
    r = cli.post("/api/backup/import", json={"memories": [{"content": "hecho A", "origin": "user", "importance": 0.9}]})
    assert r.status_code == 200 and r.json()["memories_imported"] == 1
    assert cli.app_.state.memory_store.llamadas[0][1]["origin"] == "imported"


@pytest.mark.parametrize("imp", ["abc", float("nan"), 5, -1, True, [1]])
def test_importancia_invalida_422_sin_escrituras(cli, imp):
    cuerpo = {"memories": [{"content": "bueno"}, {"content": "malo", "importance": imp}], "conversations": [{"id": "c1", "messages": []}]}
    import json
    r = cli.post("/api/backup/import", content=json.dumps(cuerpo, allow_nan=True), headers={"content-type": "application/json"})
    assert r.status_code == 422
    assert cli.app_.state.memory_store.llamadas == [] and cli.app_.state.chat_store.convs == {}


def test_esquema_y_limites(cli, monkeypatch):
    for malo in ({"memories": "x"}, {"memories": [1]}, {"memories": [{"content": 5}]}, {"memories": [{"content": "a", "source": "x" * 100}]},
                 {"conversations": [{"id": "c", "messages": ["no"]}]}, {"conversations": {"a": 1}}, [1, 2]):
        assert cli.post("/api/backup/import", json=malo).status_code == 422, malo
    monkeypatch.setattr(B, "MAX_IMPORT_MEMORIES", 2)
    assert cli.post("/api/backup/import", json={"memories": [{"content": str(i)} for i in range(3)]}).status_code == 422
    assert cli.app_.state.memory_store.llamadas == []


def test_dry_run_no_muta_y_cuenta(cli):
    cuerpo = {"memories": [{"content": "uno"}, {"content": "dos"}], "conversations": [{"id": "c1"}]}
    r = cli.post("/api/backup/import?dry_run=true", json=cuerpo).json()
    assert r["dry_run"] and r["memories_imported"] == 2 and r["conversations_imported"] == 1
    assert cli.app_.state.memory_store.llamadas == [] and cli.app_.state.chat_store.convs == {}
    assert cli.post("/api/backup/import", json={**cuerpo, "dry_run": True}).json()["dry_run"] is True
    assert cli.app_.state.memory_store.llamadas == []


def test_solo_lectura_503(cli):
    cli.app_.state.read_only_reason = "migración fallida"
    assert cli.post("/api/backup/import", json={"memories": [{"content": "x"}]}).status_code == 503
    assert cli.app_.state.memory_store.llamadas == []
    assert cli.post("/api/backup/import?dry_run=true", json={"memories": [{"content": "x"}]}).status_code == 200   # no muta


def test_idempotente(cli):
    cuerpo = {"memories": [{"content": "Hecho"}, {"content": "hecho "}], "conversations": [{"id": "c1"}, {"id": "c1"}]}
    a = cli.post("/api/backup/import", json=cuerpo).json()
    b = cli.post("/api/backup/import", json=cuerpo).json()
    assert (a["memories_imported"], a["conversations_imported"]) == (1, 1)
    assert (b["memories_imported"], b["conversations_imported"]) == (0, 0) and len(cli.app_.state.memory_store.llamadas) == 1
