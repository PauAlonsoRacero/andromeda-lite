"""PMN-010: títulos/temas/resumen derivados de un chat (reversibles, sin mover chats ni scope). Sin modelo real."""
import sqlite3

from app.chats.store import CHAT_MIGRATIONS, ChatStore, derive_meta, source_revision
from app.migrations.runner import run_migrations


def _store(tmp_path):
    db = tmp_path / "chats.db"
    assert run_migrations(db, CHAT_MIGRATIONS, backup_root=tmp_path / "backups").ok
    return ChatStore(db)


def _conv(cid="c1", texto="Quiero configurar el despliegue de Docker para la aplicación FastAPI en producción", project=None, n=2):
    msgs = [{"id": "m0", "role": "user", "content": texto}]
    for i in range(n - 1):
        msgs.append({"id": f"m{i+1}", "role": "assistant", "content": "Claro, usa un Dockerfile multi etapa."})
    c = {"id": cid, "title": "Nuevo chat", "createdAt": "2026-12-01", "updatedAt": "2026-12-02", "messages": msgs}
    if project:
        c["projectId"] = project
    return c


def test_deriva_titulo_temas_y_resumen_sin_tocar_el_chat(tmp_path):
    st = _store(tmp_path)
    st.upsert_conversation(_conv(project="p1"))
    antes = st.get("c1")
    d = st.derive("c1")
    assert d["title"].startswith("Quiero configurar") and d["topics"] and d["summary"] and d["stale"] is False
    despues = st.get("c1")
    assert despues == antes                                   # ni título, ni proyecto, ni mensajes
    assert st.derived("c1")["source_rev"] == source_revision(despues)


def test_abstencion_sin_senal(tmp_path):
    st = _store(tmp_path)
    st.upsert_conversation(_conv(texto="hola", n=1))
    assert st.derive("c1")["abstained"] is True
    assert st.derived("c1") is None
    assert derive_meta({"messages": []})["abstained"]


def test_espanol_ingles_y_mixto(tmp_path):
    for t in ("How do I deploy a FastAPI service with Docker and Postgres", "Necesito desplegar un servicio FastAPI con Docker and Postgres"):
        m = derive_meta(_conv(texto=t))
        assert not m["abstained"] and m["title"] and len(m["topics"]) <= 3


def test_titulo_manual_bloquea_el_auto_titulo(tmp_path):
    st = _store(tmp_path)
    st.upsert_conversation(_conv())
    st.update_fields("c1", title="Mi título")
    d = st.derive("c1")
    assert d["title"] == "" and d["manual_title"] is True and d["topics"]
    assert st.apply_derived_title("c1") is False
    assert st.get("c1")["title"] == "Mi título"


def test_aplicar_y_deshacer_titulo_y_no_volver_a_sugerir(tmp_path):
    st = _store(tmp_path)
    st.upsert_conversation(_conv())
    t = st.derive("c1")["title"]
    assert st.apply_derived_title("c1") and st.get("c1")["title"] == t
    assert st.reject_derived("c1", "title")
    assert st.get("c1")["title"] == "Nuevo chat"            # restaurado
    assert st.derive("c1")["title"] == ""                   # lo rechazado no se vuelve a sugerir
    assert st.derived("c1")["manual_title"] is False        # el auto-título no cuenta como manual


def test_stale_cuando_cambia_la_fuente(tmp_path):
    st = _store(tmp_path)
    st.upsert_conversation(_conv())
    st.derive("c1")
    st.append_message("c1", {"id": "x", "role": "user", "content": "otra cosa distinta"})
    assert st.derived("c1")["stale"] is True


def test_borrar_elimina_derivados(tmp_path):
    st = _store(tmp_path)
    st.upsert_conversation(_conv())
    st.derive("c1")
    st.delete("c1")
    c = sqlite3.connect(tmp_path / "chats.db")
    assert c.execute("SELECT COUNT(*) FROM chat_derived").fetchone()[0] == 0
    st.upsert_conversation(_conv())
    st.derive("c1")
    st.delete_all()
    assert c.execute("SELECT COUNT(*) FROM chat_derived").fetchone()[0] == 0


def test_vistas_por_ambito_y_orden_estable(tmp_path):
    st = _store(tmp_path)
    st.upsert_conversation(_conv("a", project="p1"))
    st.upsert_conversation(_conv("b", project="p2"))
    st.upsert_conversation(_conv("g"))
    for i in ("a", "b", "g"):
        st.derive(i)
    v1 = st.derived_views("p1")
    assert v1 and all(x["chats"] == ["a"] for x in v1)           # el tema de p2 y global no se ve desde p1
    assert all(x["chats"] == ["g"] for x in st.derived_views(None))
    assert st.derived_views("p1") == v1                           # estable
    assert st.get("a")["projectId"] == "p1"                       # nada se movió
