"""P62: esquema backend de proyectos, importación idempotente, fallo intermedio, revisiones, cuotas, Unicode y aislamiento."""
import pytest

from app.core import project_store as ps
from app.core.projects import ProjectError


@pytest.fixture(autouse=True)
def datos(tmp_path, monkeypatch):
    monkeypatch.setattr("app.core.project_store._data_dir", lambda: tmp_path)
    return tmp_path


def antiguo(i=1, **kw):     # forma de localStorage (esquema antiguo: createdAt, sin revisión)
    return {"id": f"proj-000{i}-abcdef", "name": f"Proyecto {i}", "instructions": "", "mode": "chat", "memory": "",
            "schedule": {"enabled": False}, "createdAt": "2026-10-01T10:00:00Z", "conversationIds": ["c1", "c2"], **kw}


def test_importar_dos_veces_no_duplica():
    r1 = ps.import_from_browser([antiguo(1), antiguo(2)])
    r2 = ps.import_from_browser([antiguo(1), antiguo(2)])
    assert sorted(r1["imported"]) == ["proj-0001-abcdef", "proj-0002-abcdef"] and r1["verified"]
    assert r2["imported"] == [] and sorted(r2["unchanged"]) == sorted(r1["imported"])
    assert len(ps.list_all()) == 2
    p = ps.get("proj-0001-abcdef")
    assert p["conversationIds"] == ["c1", "c2"] and p["created"] == "2026-10-01T10:00:00Z" and p["revision"] == 1


def test_fallo_intermedio_no_pierde_datos_y_se_completa_al_reintentar(datos):
    with pytest.raises(OSError):
        ps.import_from_browser([antiguo(1), antiguo(2), antiguo(3)], fail_after=1)
    assert [p["id"] for p in ps.list_all()] == ["proj-0001-abcdef"]
    assert list((datos / "projects" / "_backups").glob("*.json"))          # copia previa hecha
    r = ps.import_from_browser([antiguo(1), antiguo(2), antiguo(3)])
    assert sorted(r["imported"]) == ["proj-0002-abcdef", "proj-0003-abcdef"] and r["unchanged"] == ["proj-0001-abcdef"]
    assert not list((datos / "projects" / "proj-0001-abcdef").glob(".project-*"))   # sin temporales a medias


def test_conflicto_no_se_sobrescribe():
    ps.import_from_browser([antiguo(1)])
    r = ps.import_from_browser([antiguo(1, name="Otro nombre")])
    assert r["conflicts"][0]["id"] == "proj-0001-abcdef" and ps.get("proj-0001-abcdef")["name"] == "Proyecto 1"


def test_revisiones_sin_last_write_wins():
    p = ps.create(antiguo(4))
    a = ps.update(p["id"], {"name": "A"}, revision=1)
    assert a["revision"] == 2
    with pytest.raises(ps.ConflictError) as e:
        ps.update(p["id"], {"name": "B"}, revision=1)                     # la otra pestaña vio la revisión 1
    assert e.value.current["name"] == "A"


@pytest.mark.parametrize("malo", [{"id": "../../etc", "name": "x"}, {"id": "abc", "name": "x"}, {"id": "proj-0009-abcdef", "name": ""},
                                  {"id": "proj-0009-abcdef", "name": "x" * 201}, {"id": "proj-0009-abcdef", "name": "x", "conversationIds": "no"},
                                  {"id": "proj-0009-abcdef", "name": "x", "schedule": {"k": "v" * 5000}}])
def test_validacion_y_cuotas(malo):
    with pytest.raises(ProjectError):
        ps.normalize(malo)
    r = ps.import_from_browser([malo])
    assert r["invalid"] and not r["imported"]


def test_unicode_normalizado():
    p = ps.create(antiguo(5, name="Café — 中文 🦤"))
    assert ps.get(p["id"])["name"] == "Café — 中文 🦤"


def test_reinicio_relee_del_disco(datos):
    import json
    ps.create(antiguo(6))
    en_disco = json.loads((datos / "projects" / "proj-0006-abcdef" / "project.json").read_text(encoding="utf-8"))
    assert en_disco["name"] == "Proyecto 6" and ps.get("proj-0006-abcdef") == en_disco      # sin caché en memoria


def test_aislamiento_y_borrado_solo_metadatos(datos):
    ps.create(antiguo(7))
    ps.create(antiguo(8))
    (datos / "projects" / "proj-0007-abcdef" / "files").mkdir(parents=True)
    (datos / "projects" / "proj-0007-abcdef" / "files" / "a.md").write_text("x")
    assert ps.delete("proj-0007-abcdef") and ps.get("proj-0007-abcdef") is None
    assert (datos / "projects" / "proj-0007-abcdef" / "files" / "a.md").exists()
    assert ps.get("proj-0008-abcdef")["name"] == "Proyecto 8"


def test_api(datos, monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    c = TestClient(create_app())
    r = c.post("/api/projects/import", json={"projects": [antiguo(1)]}).json()
    assert r["imported"] == ["proj-0001-abcdef"]
    assert c.get("/api/projects").json()["projects"][0]["id"] == "proj-0001-abcdef"
    assert c.put("/api/projects/proj-0001-abcdef", json={"changes": {"name": "N"}, "revision": 1}).json()["revision"] == 2
    assert c.put("/api/projects/proj-0001-abcdef", json={"changes": {"name": "M"}, "revision": 1}).status_code == 409
    assert c.get("/api/projects/no-valido!").status_code == 404
