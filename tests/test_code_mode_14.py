"""1.4 §7 — modo Andromeda Code: carpetas registradas, trabajo dentro de la carpeta, cambios y deshacer."""
import time
from pathlib import Path

import pytest

from app.agent.capabilities import ModelCaps
from app.agent.loop import ModelReply
from app.code.folders import FolderError, FolderRegistry, check_folder
from tests.test_agent_loop import _client, call, guion


@pytest.fixture
def dd(tmp_path):
    d = tmp_path / "datos"
    d.mkdir()
    return d


def test_acepta_una_carpeta_de_proyecto(tmp_path, dd, monkeypatch):
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    p = tmp_path / "proyecto"
    p.mkdir()
    assert check_folder(str(p), dd) == p.resolve()


def test_rechaza_raices_peligrosas(tmp_path, dd, monkeypatch):
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    (tmp_path / ".ssh").mkdir()
    (tmp_path / "a" / ".aws").mkdir(parents=True)
    f = tmp_path / "archivo.txt"
    f.write_text("x")
    malos = ["", "relativa/x", "/", str(tmp_path), "/etc", "/usr/lib", str(tmp_path / ".ssh"), str(tmp_path / "a" / ".aws"),
             str(dd), str(dd / "sub"), str(tmp_path / "no-existe"), str(f), "a\0b"]
    for m in malos:
        with pytest.raises(FolderError):
            check_folder(m, dd)


def test_symlink_se_resuelve_antes_de_validar(tmp_path, dd, monkeypatch):
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    enlace = tmp_path / "enlace"
    enlace.symlink_to("/etc")
    with pytest.raises(FolderError):
        check_folder(str(enlace), dd)


def test_registro_persiste_limita_y_quita(tmp_path, dd, monkeypatch):
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    r = FolderRegistry(dd)
    a = tmp_path / "a"
    a.mkdir()
    fa = r.add(str(a))
    assert r.add(str(a))["id"] == fa["id"] and len(r.list()) == 1          # sin duplicados
    assert FolderRegistry(dd).list()[0]["path"] == str(a.resolve())          # persistido
    assert r.resolve(fa["id"]) == a.resolve()
    assert r.remove(fa["id"]) and not r.remove(fa["id"])
    with pytest.raises(FolderError):
        r.resolve(fa["id"])
    import app.code.folders as fo
    monkeypatch.setattr(fo, "MAX_FOLDERS", 2)
    for n in "bc":
        (tmp_path / n).mkdir()
        r.add(str(tmp_path / n))
    (tmp_path / "d").mkdir()
    with pytest.raises(FolderError, match="máximo"):
        r.add(str(tmp_path / "d"))


def test_carpeta_borrada_se_detecta_al_usarla(tmp_path, dd, monkeypatch):
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    r = FolderRegistry(dd)
    a = tmp_path / "a"
    a.mkdir()
    fid = r.add(str(a))["id"]
    a.rmdir()
    assert r.list()[0]["exists"] is False
    with pytest.raises(FolderError):
        r.resolve(fid)


def _espera(c, jid):
    for _ in range(200):
        r = c.get(f"/api/agent/jobs/{jid}").json()
        if r["status"] not in ("running", "waiting_approval"):
            return r
        time.sleep(0.05)
    raise AssertionError(r)


def test_api_completa_el_agente_trabaja_en_la_carpeta_y_se_ve_y_deshace(tmp_path, monkeypatch):
    import app.routes.agent as ar
    chat = guion(ModelReply("", [call("write_file", path="nuevo.txt", content="hola\n")]), ModelReply("Hecho."))
    monkeypatch.setattr(ar, "make_chat", lambda *a, **k: chat)

    async def caps(*a, **k):
        return ModelCaps(tools=True)
    monkeypatch.setattr(ar, "model_capabilities", caps)
    proyecto = tmp_path / "proyecto"
    proyecto.mkdir()
    (proyecto / "viejo.txt").write_text("v1\n")
    with _client(tmp_path, monkeypatch) as c:
        pre = c.get("/api/code/presets").json()
        assert "refactor" in pre["profiles"] and "plan" in pre["permission_modes"]
        fid = c.post("/api/code/folders", json={"path": str(proyecto)}).json()["id"]
        assert c.get("/api/code/folders").json()["folders"][0]["id"] == fid
        assert c.post("/api/code/folders", json={"path": "/etc"}).status_code == 400

        r = c.post("/api/agent/jobs", json={"messages": [{"role": "user", "content": "crea nuevo.txt"}], "model": "m",
                                            "folder_id": fid, "permission_mode": "accept_edits"}).json()
        fin = _espera(c, r["job_id"])
        assert fin["status"] == "done"
        assert (proyecto / "nuevo.txt").read_text() == "hola\n"                  # escribió en la carpeta elegida…
        assert not (tmp_path / "ws" / "nuevo.txt").exists()                      # …y no en el workspace por defecto

        cps = c.get(f"/api/code/folders/{fid}/checkpoints", params={"conv": f"code:{fid}"}).json()["checkpoints"]
        assert len(cps) == 1
        ch = c.get(f"/api/code/folders/{fid}/changes/{cps[0]['id'] if 'id' in cps[0] else cps[0]['cp']}").json()
        assert [f["path"] for f in ch["files"]] == ["nuevo.txt"] and "+hola" in ch["files"][0]["diff"]
        cp = cps[0].get("id", cps[0].get("cp"))
        assert c.post(f"/api/code/folders/{fid}/checkpoints/{cp}/restore", json={}).status_code == 200
        assert not (proyecto / "nuevo.txt").exists() and (proyecto / "viejo.txt").exists()


def test_el_trabajo_rechaza_rutas_libres_y_ids_falsos(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as c:
        for folder in ("/etc", "../../x", "inexistente"):
            r = c.post("/api/agent/jobs", json={"messages": [{"role": "user", "content": "x"}], "model": "m", "folder_id": folder})
            assert r.status_code == 400, folder
        assert c.get("/api/code/folders/nope/checkpoints").status_code == 404
        assert c.delete("/api/code/folders/nope").status_code == 404


def test_desregistrar_corta_el_acceso(tmp_path, monkeypatch):
    proyecto = tmp_path / "p"
    proyecto.mkdir()
    with _client(tmp_path, monkeypatch) as c:
        fid = c.post("/api/code/folders", json={"path": str(proyecto)}).json()["id"]
        assert c.delete(f"/api/code/folders/{fid}").status_code == 200
        r = c.post("/api/agent/jobs", json={"messages": [{"role": "user", "content": "x"}], "model": "m", "folder_id": fid})
        assert r.status_code == 400


def test_solo_lectura_en_plan_no_escribe_en_la_carpeta(tmp_path, monkeypatch):
    import app.routes.agent as ar
    chat = guion(ModelReply("", [call("write_file", path="x.txt", content="no")]), ModelReply("Listo."))
    monkeypatch.setattr(ar, "make_chat", lambda *a, **k: chat)

    async def caps(*a, **k):
        return ModelCaps(tools=True)
    monkeypatch.setattr(ar, "model_capabilities", caps)
    proyecto = tmp_path / "p"
    proyecto.mkdir()
    with _client(tmp_path, monkeypatch) as c:
        fid = c.post("/api/code/folders", json={"path": str(proyecto)}).json()["id"]
        r = c.post("/api/agent/jobs", json={"messages": [{"role": "user", "content": "x"}], "model": "m", "folder_id": fid, "mode": "plan"}).json()
        _espera(c, r["job_id"])
        assert not Path(proyecto / "x.txt").exists()
