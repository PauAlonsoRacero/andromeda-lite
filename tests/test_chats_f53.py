"""F53 — conversaciones en SQLite + FTS5, API incremental, importación del JSON antiguo."""
import json
import sqlite3

from app.chats.store import CHAT_MIGRATIONS, ChatStore, import_legacy_ui_state
from app.migrations.runner import run_migrations


def _store(tmp_path):
    db = tmp_path / "chats.db"
    assert run_migrations(db, CHAT_MIGRATIONS, backup_root=tmp_path / "backups").ok
    return ChatStore(db)


def _conv(i="c1", **kw):
    c = {"id": i, "title": "Coche", "createdAt": "2026-10-01T10:00:00Z", "updatedAt": "2026-10-02T10:00:00Z",
         "favorite": True, "projectId": "p1", "customFlag": {"a": [1, 2]},
         "messages": [
             {"id": "m1", "role": "user", "content": "quiero un audi tt mk1", "timestamp": "t1",
              "attachments": {"images": ["data:image/png;base64,AAA"], "files": [{"name": "a.txt", "text": "hola"}]}},
             {"id": "m2", "role": "assistant", "content": "Mira en Milanuncios", "timestamp": "t2",
              "metadata": {"model_used": "gemma3:27b", "tokens": 12}, "sources": [{"url": "https://x.com"}]}]}
    c.update(kw)
    return c


def test_roundtrip_fidelity(tmp_path):
    s = _store(tmp_path)
    c = _conv()
    s.replace_all([c])
    assert s.list_conversations() == [c]
    assert s.get("c1") == c


def test_odd_shapes_roundtrip(tmp_path):
    s = _store(tmp_path)
    c = {"id": "x", "messages": [{"role": "user", "content": "hola", "attachments": {"images": []}},
                                 {"role": "assistant", "content": None},
                                 {"role": "user", "content": "z", "attachments": ["raro"]}]}
    s.replace_all([c])
    assert s.get("x")["messages"] == c["messages"]


def test_replace_all_removes_missing_and_keeps_order(tmp_path):
    s = _store(tmp_path)
    s.replace_all([_conv("a"), _conv("b"), _conv("c")])
    s.replace_all([_conv("c"), _conv("a")])
    assert [c["id"] for c in s.list_conversations()] == ["c", "a"]


def test_replace_all_is_atomic(tmp_path):
    s = _store(tmp_path)
    s.replace_all([_conv("a")])
    malo = _conv("b")
    malo["messages"][0]["content"] = {1, 2}          # no serializable
    try:
        s.replace_all([_conv("a", title="nuevo"), malo])
    except Exception:
        pass
    assert s.get("a")["title"] == "Coche"


def test_incognito_never_written(tmp_path):
    s = _store(tmp_path)
    s.replace_all([_conv("a"), _conv("b", incognito=True)])
    assert [c["id"] for c in s.list_conversations()] == ["a"]
    assert s.upsert_conversation(_conv("z", incognito=True)) is False
    assert s.get("z") is None


def test_incremental_ops_and_cascade(tmp_path):
    s = _store(tmp_path)
    s.replace_all([_conv("a")])
    assert s.append_message("a", {"id": "m3", "role": "user", "content": "otra cosa"})
    assert len(s.get("a")["messages"]) == 3
    assert s.append_message("nope", {"role": "user", "content": "x"}) is False
    assert s.update_fields("a", title="Nuevo", favorite=False)
    assert s.get("a")["title"] == "Nuevo" and s.get("a")["favorite"] is False
    assert s.delete("a")
    c = sqlite3.connect(tmp_path / "chats.db")
    assert c.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM attachments").fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM messages_fts WHERE messages_fts MATCH 'audi'").fetchone()[0] == 0


def test_unchanged_messages_are_not_rewritten(tmp_path):
    s = _store(tmp_path)
    s.replace_all([_conv("a")])
    c = sqlite3.connect(tmp_path / "chats.db")
    antes = [r[0] for r in c.execute("SELECT seq FROM messages ORDER BY idx")]
    cv = _conv("a")
    cv["messages"].append({"role": "user", "content": "nuevo"})
    s.replace_all([cv])
    despues = [r[0] for r in c.execute("SELECT seq FROM messages ORDER BY idx")]
    assert despues[:2] == antes and len(despues) == 3


def test_fts_search_accent_insensitive_and_exclude(tmp_path):
    s = _store(tmp_path)
    s.replace_all([_conv("a"), {"id": "b", "title": "Otra", "messages": [
        {"role": "user", "content": "receta de pasta carbonara"},
        {"role": "assistant", "content": "Huevo y guanciale."}]}])
    r = s.search("¿recuerdas el audi tt mk1 que te dije?")
    assert len(r) == 1 and "milanuncios" in r[0]["assistant"].lower()
    assert s.search("¿recuerdas el audi tt mk1?", excluir=["quiero un audi tt mk1"]) == []
    s.replace_all([{"id": "d", "messages": [{"role": "user", "content": "la canción sobre el camión"},
                                            {"role": "assistant", "content": "ok"}]}])
    assert s.search("recuerdas la cancion camion")


def test_legacy_import_full_backup_and_idempotent(tmp_path):
    ui = tmp_path / "ui_state.json"
    convs = [_conv("a"), _conv("b", title="B")]
    ui.write_text(json.dumps({"andromeda_conversations": convs, "theme": "dark"}))
    s = _store(tmp_path)
    assert import_legacy_ui_state(s, ui, tmp_path / "backups") == 2
    assert s.list_conversations() == convs
    assert list((tmp_path / "backups").glob("*-ui_state.json"))
    assert json.loads(ui.read_text())["theme"] == "dark"
    assert "andromeda_conversations" not in json.loads(ui.read_text())
    assert import_legacy_ui_state(s, ui, tmp_path / "backups") == 0
    assert s.count() == 2


def _client(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from fastapi.testclient import TestClient

    from app import create_app
    return TestClient(create_app())


def test_uistate_compat_and_api(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as c:
        convs = [_conv("a"), _conv("b", incognito=True)]
        assert c.put("/api/uistate/andromeda_conversations", json={"value": convs}).status_code == 200
        got = c.get("/api/uistate/andromeda_conversations").json()["value"]
        assert [x["id"] for x in got] == ["a"] and got[0] == _conv("a")
        assert c.get("/api/uistate").json()["state"]["andromeda_conversations"][0]["id"] == "a"
        assert c.get("/api/chats").json()["conversations"][0]["messages"] == 2
        assert c.get("/api/chats/a").json()["title"] == "Coche"
        assert c.post("/api/chats/a/messages", json={"role": "user", "content": "x"}).status_code == 200
        assert len(c.get("/api/chats/a").json()["messages"]) == 3
        assert c.patch("/api/chats/a", json={"title": "N"}).status_code == 200
        assert c.get("/api/chats/a").json()["title"] == "N"
        assert c.get("/api/chats", params={"q": "audi mk1"}).json()["results"]
        assert c.delete("/api/chats/a").status_code == 200
        assert c.get("/api/chats/a").status_code == 404
        assert c.put("/api/uistate/andromeda_conversations", json={"value": "mal"}).status_code == 400


def test_startup_imports_legacy_json(tmp_path, monkeypatch):
    (tmp_path / "ui_state.json").write_text(json.dumps({"andromeda_conversations": [_conv("a")]}))
    with _client(tmp_path, monkeypatch) as c:
        assert c.get("/api/uistate/andromeda_conversations").json()["value"] == [_conv("a")]
