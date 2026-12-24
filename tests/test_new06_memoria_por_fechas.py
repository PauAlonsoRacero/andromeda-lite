"""NEW-06 — memoria por fechas: fecha del hecho ≠ fecha de registro, fecha desconocida explícita, consulta por intervalo y
ámbito con evidencia y versiones. Lo revocado o rechazado no reaparece al pedir una fecha histórica."""
import asyncio

import pytest

from app.memory import store as S


def run(c):
    return asyncio.run(c)


@pytest.fixture
def store(tmp_path):
    s = S.SemanticMemoryStore(db_path=str(tmp_path / "memory.db"), ollama_url="http://127.0.0.1:1")
    yield s
    s.close()


def _versiones(store):
    """v1 registrada en marzo; corregida (v2) en junio."""
    v1 = run(store.add_fact("El proveedor de correo es Postmark", created_at="2026-03-01T10:00:00Z",
                            event_date="2026-02-15", decide=False))
    v2 = run(store.add_fact("El proveedor de correo es Amazon SES", created_at="2026-06-01T10:00:00Z", decide=False))
    with store._lock:
        c = store._db()
        c.execute("UPDATE memories SET valid_until=?, superseded_by=? WHERE id=?", ("2026-06-01T10:00:00Z", v2, v1))
        c.commit()
        store._touch()
    return v1, v2


def test_fecha_del_hecho_distinta_de_la_de_registro_y_desconocida_explicita(store):
    v1, v2 = _versiones(store)
    items = {i["id"]: i for i in store.timeline("proveedor correo").items}
    assert items[v1]["event_date"] == "2026-02-15" and items[v1]["recorded_at"] == "2026-03-01T10:00:00Z"
    assert items[v1]["event_date_known"] is True
    assert items[v2]["event_date"] is None and items[v2]["event_date_known"] is False


def test_antes_y_despues_de_una_correccion(store):
    v1, v2 = _versiones(store)
    antes = store.timeline("proveedor correo", as_of="2026-04-01")
    despues = store.timeline("proveedor correo", as_of="2026-07-01")
    assert [i["id"] for i in antes.items] == [v1] and [i["id"] for i in despues.items] == [v2]
    assert antes.items[0]["superseded_by"] == v2                                 # versiones enlazadas
    assert antes.items[0]["evidence"] == ["declaration"]                        # con evidencia, no narración


def test_que_cambio_en_un_intervalo(store):
    v1, v2 = _versiones(store)
    rr = store.timeline("proveedor correo", since="2026-05-01", until="2026-06-30")
    assert {i["id"] for i in rr.items} == {v1, v2} and rr.status == "found"     # v1 dejó de valer y v2 empezó
    assert store.timeline("proveedor correo", since="2026-07-01").status == "no_match"


def test_correccion_retroactiva_conserva_el_hecho_anterior(store):
    v1, v2 = _versiones(store)
    with store._lock:
        store._db().execute("UPDATE memories SET event_date=? WHERE id=?", ("2026-01-10", v2))
        store._db().commit()
    rr = store.timeline("proveedor correo", since="2026-01-01", until="2026-01-31", basis="event")
    assert [i["id"] for i in rr.items] == [v2]


def test_fecha_desconocida_hace_parcial_la_consulta_por_fecha_del_hecho(store):
    run(store.add_fact("La auditoría la hizo Deloitte", event_date="2025-11-03"))
    run(store.add_fact("La auditoría costó 12000 euros"))                     # sin fecha del hecho
    rr = store.timeline("auditoría", since="2025-11-01", until="2025-11-30", basis="event")
    assert rr.status == "partial" and rr.reason_code == "event_date_unknown" and len(rr.items) == 1
    assert "podrían pertenecer" in rr.explain()


def test_zona_horaria(store):
    mid = run(store.add_fact("Se desplegó la versión 3", created_at="2026-05-01T22:30:00Z", decide=False))
    # 00:15 del 2 de mayo en Madrid (+02:00) = 22:15 UTC del 1 de mayo: aún no estaba registrado
    assert store.timeline("desplegó versión", as_of="2026-05-02T00:15:00+02:00").status == "no_match"
    assert [i["id"] for i in store.timeline("desplegó versión", as_of="2026-05-02T00:45:00+02:00").items] == [mid]


def test_documentos_contradictorios_se_devuelven_ambos_con_procedencia(store):
    a = run(store.add_fact("El SLA es 99,9 %", origin="web", source_ref="doc:contrato", decide=False))
    b = run(store.add_fact("El SLA es 99,5 %", origin="file", source_ref="doc:anexo", decide=False))
    items = {i["id"]: i for i in store.timeline("SLA").items}
    assert items[a]["source_ref"] == "doc:contrato" and items[b]["source_ref"] == "doc:anexo"


def test_ambito_y_proyectos(store):
    run(store.add_fact("El cliente prefiere facturas trimestrales", scope="project:a"))
    assert store.timeline("cliente facturas", scope="project:b").status == "no_match"
    assert store.timeline("cliente facturas", scope="project:a").status == "found"


def test_fuente_revocada_no_reaparece_en_fecha_historica(store):
    mid = run(store.add_fact("La clave de la API caduca en mayo", origin="web", source_ref="doc:filtrado",
                             created_at="2026-01-10T00:00:00Z", decide=False))
    assert store.timeline("clave API", as_of="2026-02-01").items
    store.revoke_source("doc:filtrado")
    assert store.timeline("clave API", as_of="2026-02-01").status == "no_match"
    assert mid not in {i["id"] for i in store.timeline("clave API", since="2026-01-01").items}


def test_rechazado_y_borrado_no_reaparecen(store):
    r = run(store.add_fact("Trabaja los sábados", origin="ai", created_at="2026-01-10T00:00:00Z", decide=False))
    d = run(store.add_fact("Tiene un perro llamado Toby", created_at="2026-01-10T00:00:00Z", decide=False))
    store.reject(r)
    run(store.delete(d))
    ids = {i["id"] for i in store.timeline("", as_of="2026-02-01").items}
    assert r not in ids and d not in ids


def _client(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from fastapi.testclient import TestClient
    from app import create_app
    return TestClient(create_app())


def test_http_timeline(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as c:
        run(c.app.state.memory_store.add_fact("El sprint empieza los miércoles", event_date="2026-09-02"))
        r = c.get("/api/memory/timeline", params={"q": "sprint", "since": "2026-09-01", "until": "2026-09-30",
                                                  "basis": "event"}).json()
        assert r["status"] == "found" and r["results"][0]["event_date"] == "2026-09-02"
        assert c.get("/api/memory/timeline", params={"as_of": "ayer"}).status_code == 422
        assert c.get("/api/memory/timeline", params={"basis": "otro"}).status_code == 422
        assert c.get("/api/memory/timeline", params={"scope": "../x"}).status_code == 422
