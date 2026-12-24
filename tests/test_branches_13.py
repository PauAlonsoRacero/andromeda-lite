"""Las ramas de un mensaje (editar → versiones) sobreviven al guardado de la conversación."""
import logging

logging.disable(logging.CRITICAL)


def test_el_almacen_conserva_las_ramas(tmp_path):
    from app.chats.store import CHAT_MIGRATIONS, ChatStore
    from app.migrations.runner import run_migrations
    db = tmp_path / "chats.db"
    assert run_migrations(db, CHAT_MIGRATIONS, backup_root=tmp_path / "backups").ok
    st = ChatStore(db)
    cola = [{"id": "u2", "role": "user", "content": "vieja"}, {"id": "a2", "role": "assistant", "content": "r vieja"}]
    conv = {"id": "c1", "title": "t", "messages": [
        {"id": "u1", "role": "user", "content": "hola"},
        {"id": "u3", "role": "user", "content": "nueva", "branches": {"tails": [cola, None], "cur": 1}},
        {"id": "a3", "role": "assistant", "content": "r nueva", "metadata": {"thinking": "pienso"}},
    ]}
    st.upsert_conversation(conv)
    got = st.get("c1")
    m = got["messages"][1]
    assert m["branches"]["cur"] == 1 and m["branches"]["tails"][1] is None
    assert [x["content"] for x in m["branches"]["tails"][0]] == ["vieja", "r vieja"]
    assert got["messages"][2]["metadata"]["thinking"] == "pienso"
