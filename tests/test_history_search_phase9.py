"""Fase 9.6.2 · búsqueda en el historial de chats: tildes, filtros por proyecto/fecha/autor, borrado e incógnito."""
import pytest

from app.chats.store import CHAT_MIGRATIONS, ChatStore
from app.migrations.runner import run_migrations


@pytest.fixture
def st(tmp_path):
    db = tmp_path / "chats.db"
    assert run_migrations(db, CHAT_MIGRATIONS, backup_root=tmp_path / "backups").ok
    s = ChatStore(db)
    s.replace_all([
        {"id": "a", "title": "Inversión", "createdAt": "2026-09-01", "updatedAt": "2026-09-02", "projectId": "fin",
         "messages": [{"id": "1", "role": "user", "content": "¿Cuál es la mejor acción para el largo plazo?", "timestamp": "2026-09-01T10:00:00Z"},
                      {"id": "2", "role": "assistant", "content": "Un fondo indexado global reduce el riesgo de una sola acción.", "timestamp": "2026-09-01T10:01:00Z"}]},
        {"id": "b", "title": "Viaje", "createdAt": "2026-10-10", "updatedAt": "2026-10-11", "projectId": "ocio",
         "messages": [{"id": "1", "role": "user", "content": "Presupuesto del viaje a Suiza", "timestamp": "2026-10-10T09:00:00Z"},
                      {"id": "2", "role": "assistant", "content": "Reserva con antelación; el presupuesto medio es de 1.500 CHF.", "timestamp": "2026-10-10T09:01:00Z"}]},
        {"id": "c", "title": "Sin proyecto", "createdAt": "2026-10-15", "updatedAt": "2026-10-15",
         "messages": [{"id": "1", "role": "user", "content": "Receta de tortilla sin cebolla", "timestamp": "2026-10-15T20:00:00Z"}]},
    ])
    return s


def ids(r):
    return [x["conversation_id"] for x in r["results"]]


def test_sin_tildes_encuentra_con_tildes(st):
    assert set(ids(st.search_history("accion"))) == {"a"}
    assert set(ids(st.search_history("ACCIÓN"))) == {"a"}
    assert set(ids(st.search_history("inversion"))) <= {"a"}


def test_todas_las_palabras_deben_aparecer_y_la_ultima_es_prefijo(st):
    assert set(ids(st.search_history("presup viaje"))) == {"b"}
    assert st.search_history("presupuesto tortilla")["total"] == 0              # AND, no OR
    assert st.search_history("presup")["total"] >= 1                           # prefijo


def test_filtro_por_proyecto_y_fecha_y_autor(st):
    assert set(ids(st.search_history("presupuesto", project_id="fin"))) == set()
    assert set(ids(st.search_history("presupuesto", project_id="ocio"))) == {"b"}
    assert set(ids(st.search_history("viaje OR tortilla", since="2026-10-12"))) == set()
    assert set(ids(st.search_history("tortilla", since="2026-10-12"))) == {"c"}
    assert set(ids(st.search_history("accion", until="2026-09-01"))) == {"a"}      # fecha sin hora: incluye todo ese día
    assert {r["role"] for r in st.search_history("presupuesto", role="assistant")["results"]} == {"assistant"}


def test_fragmento_con_la_coincidencia_marcada(st):
    r = st.search_history("suiza")["results"][0]
    assert "«" in r["snippet"] and "»" in r["snippet"] and r["title"] == "Viaje"


def test_lo_borrado_no_aparece(st):
    assert st.search_history("tortilla")["total"] == 1
    st.delete("c")
    assert st.search_history("tortilla")["total"] == 0


def test_entrada_vacia_o_con_sintaxis_fts_no_rompe(st):
    assert st.search_history("")["results"] == []
    assert st.search_history('"""  ** NEAR(')["total"] == 0                    # los términos se entrecomillan: no se interpreta sintaxis
    assert st.search_history("'; DROP TABLE messages;--")["total"] == 0
    assert st.count() == 3


def test_paginacion_y_tope(st):
    r = st.search_history("el", limit=1)
    assert len(r["results"]) <= 1
    assert st.search_history("accion", limit=10_000)["total"] >= 1


def test_ruta_http(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    with TestClient(create_app()) as c:
        cs = c.app.state.chat_store
        cs.replace_all([{"id": "x", "title": "T", "createdAt": "2026-10-01", "updatedAt": "2026-10-01",
                         "messages": [{"id": "1", "role": "user", "content": "la acción de hoy", "timestamp": "2026-10-01T00:00:00Z"}]}])
        r = c.get("/api/chats/search", params={"q": "accion"})
        assert r.status_code == 200 and r.json()["total"] == 1
        assert c.get("/api/chats/search").status_code == 422                       # q obligatorio
