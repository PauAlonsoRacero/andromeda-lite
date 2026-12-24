"""F76 / §4.13 — «Exportar todo» / «Importar»: zip con manifiesto y hashes, vista previa, fusión sin borrar."""
import io
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import create_app


def _app(tmp_path, monkeypatch, name="a"):
    d = tmp_path / name
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(d))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / (name + "ws")))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    return TestClient(create_app()), d


def _conv(i, texto="hola"):
    return {"id": f"c{i}", "title": f"Chat {i}", "messages": [{"role": "user", "content": texto}], "createdAt": 1700000000 + i}


def _poblar(c):
    c.app.state.chat_store.upsert_conversation(_conv(1, "pregunta uno"))
    c.app.state.chat_store.upsert_conversation(_conv(2, "pregunta dos"))
    for t in ("Me llamo Pau y vivo en Badalona", "Mi color favorito es el azul"):
        assert c.post("/api/memory", json={"content": t, "importance": 0.9, "category": "personal"}).status_code in (200, 201)
    (Path(c.app.state.settings.memory_db_path).parent / "user_skills" / "mia").mkdir(parents=True, exist_ok=True)
    (Path(c.app.state.settings.memory_db_path).parent / "user_skills" / "mia" / "SKILL.md").write_text("---\nname: mia\n---\nhola", encoding="utf-8")
    c.app.state.memory_profile.upsert_fact("nombre", "Me llamo Pau")


def _zip(c):
    r = c.post("/api/backup/export")
    assert r.status_code == 200, r.text
    return r.json()


def test_exporta_zip_con_manifiesto_hashes_y_lo_excluido(tmp_path, monkeypatch):
    with _app(tmp_path, monkeypatch)[0] as c:
        _poblar(c)
        info = _zip(c)
        assert info["path"].endswith(".zip") and info["conversations"] == 2 and info["memories"] == 2
        z = zipfile.ZipFile(info["path"])
        m = json.loads(z.read("manifest.json"))
        assert m["format"] == 3 and m["encrypted"] is False
        import hashlib
        for n, meta in m["files"].items():
            assert hashlib.sha256(z.read(n)).hexdigest() == meta["sha256"], n
        assert {"conversations.json", "memories.json", "memory_profile.json", "user_skills/mia/SKILL.md"} <= set(m["files"])
        quedan_fuera = " ".join(e["que"] for e in m["excluded"])
        assert "claves" in quedan_fuera and "versiones" in quedan_fuera       # lo que NO incluye, dicho claramente
        mems = json.loads(z.read("memories.json"))
        assert all(x["created_at"] and x["importance"] == 0.8 for x in mems)


def test_no_se_exportan_secretos_de_ui_state(tmp_path, monkeypatch):
    with _app(tmp_path, monkeypatch)[0] as c:
        d = Path(c.app.state.settings.memory_db_path).parent
        (d / "ui_state.json").write_text(json.dumps({"tema": "oscuro", "ia": {"provider": "x", "api_key": "sk-SECRETO", "token": "t0k"}}), encoding="utf-8")
        z = zipfile.ZipFile(_zip(c)["path"])
        txt = z.read("ui_state.json").decode()
        assert "sk-SECRETO" not in txt and "t0k" not in txt and "oscuro" in txt
        assert not any("secret" in n.lower() for n in z.namelist())


def test_restaurar_en_otro_equipo_conserva_fechas_e_importancia_y_no_duplica(tmp_path, monkeypatch):
    with _app(tmp_path, monkeypatch, "a")[0] as c:
        _poblar(c)
        origen = _zip(c)["path"]
        fechas = {m["content"]: m["created_at"] for m in json.loads(zipfile.ZipFile(origen).read("memories.json"))}
    data = Path(origen).read_bytes()
    with _app(tmp_path, monkeypatch, "b")[0] as c2:
        rep = c2.post("/api/backup/inspect", files={"file": ("x.zip", data, "application/zip")}).json()
        assert rep["ok"] and rep["conversations"] == {"total": 2, "nuevas": 2} and rep["memories"]["nuevas"] == 2
        assert c2.app.state.chat_store.count() == 0                            # la vista previa NO escribe
        res = c2.post("/api/backup/restore", json={"name": rep["name"]}).json()
        assert res["ok"] and res["conversations"] == 2 and res["memories"] == 2 and res["safety_copy"].endswith(".zip")
        import asyncio
        mems = asyncio.run(c2.app.state.memory_store.list_all(include_superseded=True))
        assert {m["content"]: m["created_at"] for m in mems} == fechas          # fecha original conservada
        assert all(m["importance"] == 0.8 for m in mems)
        assert (Path(c2.app.state.settings.memory_db_path).parent / "user_skills" / "mia" / "SKILL.md").exists()
        # segunda vez: nada nuevo, nada duplicado
        res2 = c2.post("/api/backup/restore", json={"name": rep["name"]}).json()
        assert res2["conversations"] == 0 and res2["memories"] == 0 and res2["memories_skipped"] == 2
        assert c2.app.state.chat_store.count() == 2


def test_restaurar_nunca_borra_lo_que_ya_tienes(tmp_path, monkeypatch):
    with _app(tmp_path, monkeypatch, "a")[0] as c:
        _poblar(c)
        ruta = _zip(c)["path"]
    with _app(tmp_path, monkeypatch, "b")[0] as c2:
        c2.app.state.chat_store.upsert_conversation(_conv(9, "mía"))
        c2.post("/api/memory", json={"content": "Dato que solo existe aquí"})
        name = c2.post("/api/backup/inspect", files={"file": ("x.zip", Path(ruta).read_bytes(), "application/zip")}).json()["name"]
        c2.post("/api/backup/restore", json={"name": name})
        assert {x["id"] for x in c2.app.state.chat_store.list_conversations()} == {"c1", "c2", "c9"}
        import asyncio
        assert any("solo existe aquí" in m["content"] for m in asyncio.run(c2.app.state.memory_store.list_all()))


def test_hash_alterado_se_rechaza_y_no_se_escribe_nada(tmp_path, monkeypatch):
    with _app(tmp_path, monkeypatch, "a")[0] as c:
        _poblar(c)
        ruta = _zip(c)["path"]
    buf = io.BytesIO()
    with zipfile.ZipFile(ruta) as zin, zipfile.ZipFile(buf, "w") as zout:
        for i in zin.infolist():
            datos = zin.read(i.filename)
            if i.filename == "conversations.json":
                datos = datos.replace(b"pregunta uno", b"PREGUNTA XXX")
            zout.writestr(i.filename, datos)
    with _app(tmp_path, monkeypatch, "b")[0] as c2:
        r = c2.post("/api/backup/inspect", files={"file": ("x.zip", buf.getvalue(), "application/zip")})
        assert r.status_code == 422 and "hash" in r.json()["error"]
        assert c2.app.state.chat_store.count() == 0


@pytest.mark.parametrize("nombre", ["../fuera.txt", "/abs/x", "projects/../../x", "otra/cosa.txt", "C:/x"])
def test_zip_con_rutas_peligrosas_se_rechaza(tmp_path, monkeypatch, nombre):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("manifest.json", json.dumps({"app": "andromeda-lite", "format": 3, "files": {}}))
        z.writestr(nombre, "x")
    with _app(tmp_path, monkeypatch)[0] as c:
        r = c.post("/api/backup/inspect", files={"file": ("x.zip", buf.getvalue(), "application/zip")})
        assert r.status_code == 422 and "ruta no permitida" in r.json()["error"]


def test_archivos_basura_y_versiones_futuras(tmp_path, monkeypatch):
    with _app(tmp_path, monkeypatch)[0] as c:
        r = c.post("/api/backup/inspect", files={"file": ("x.zip", b"esto no es un zip", "application/zip")})
        assert r.status_code == 422 and "no es un .zip" in r.json()["error"]
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("manifest.json", json.dumps({"app": "andromeda-lite", "format": 99, "files": {}}))
        r = c.post("/api/backup/inspect", files={"file": ("x.zip", buf.getvalue(), "application/zip")})
        assert r.status_code == 422 and "más nueva" in r.json()["error"]


def test_nombre_de_copia_no_permite_recorrer_carpetas(tmp_path, monkeypatch):
    with _app(tmp_path, monkeypatch)[0] as c:
        assert c.post("/api/backup/restore", json={"name": "../../etc/passwd"}).status_code == 400
        assert c.post("/api/backup/restore", json={"name": "andromeda-nada.zip"}).status_code == 404


def test_import_json_antiguo_conserva_campos_y_restaura_conversaciones(tmp_path, monkeypatch):
    with _app(tmp_path, monkeypatch)[0] as c:
        cuerpo = {"memories": [{"content": "Vivo en Badalona", "importance": 0.8, "created_at": "2025-01-02T03:04:05Z"},
                               {"content": "Vivo en Badalona"}], "conversations": [_conv(5)]}
        r = c.post("/api/backup/import", json=cuerpo).json()
        assert r["memories_imported"] == 1 and r["memories_skipped"] == 1 and r["conversations_imported"] == 1
        import asyncio
        m = asyncio.run(c.app.state.memory_store.list_all())[0]
        assert m["importance"] == 0.8 and m["created_at"].startswith("2025-01-02")


def test_las_copias_no_estan_cifradas_y_el_manifiesto_lo_avisa(tmp_path, monkeypatch):
    with _app(tmp_path, monkeypatch)[0] as c:
        assert any("no está cifrada" in w for w in _zip(c)["warnings"])
