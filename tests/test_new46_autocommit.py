"""NEW-46 — commits automáticos opcionales por cambio aprobado: rama aislada, commit revertible por cada archivo aceptado, trabajo de la
persona intacto (rama, índice, HEAD y cambios sin commit), deshacer en Andromeda = commit de deshacer coherente, nunca push.
Usa un repositorio git LOCAL temporal (sin red)."""
import inspect
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.code import git

pytestmark = pytest.mark.skipif(not git.available(), reason="git no está instalado")


def sh(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout


@pytest.fixture
def repo(tmp_path):
    proj = tmp_path / "proy"
    proj.mkdir()
    sh(proj, "init", "-q", "-b", "main")
    sh(proj, "config", "user.email", "yo@ejemplo.com")
    sh(proj, "config", "user.name", "Yo")
    (proj / "a.txt").write_text("uno\n")
    (proj / "b.txt").write_text("be\n")
    sh(proj, "add", ".")
    sh(proj, "commit", "-q", "-m", "inicial")
    return proj


@pytest.fixture
def cliente(tmp_path, monkeypatch, repo):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws0"))
    (tmp_path / "ws0").mkdir(exist_ok=True)
    from app import create_app
    app = create_app()
    with TestClient(app, base_url="http://127.0.0.1:8771") as c:
        h = {"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"}
        r = c.post("/api/code/folders", headers=h, json={"path": str(repo)}).json()
        fid = r.get("id") or r["folder"]["id"]
        yield c, h, fid


def _show(repo, ref, path):
    try:
        return sh(repo, "show", f"{ref}:{path}")
    except subprocess.CalledProcessError:
        return None


def test_desactivado_por_defecto_no_hace_commits(cliente, repo):
    c, h, fid = cliente
    assert c.get(f"/api/code/folders/{fid}/autocommit", headers=h).json()["enabled"] is False
    from app.routes.code import _store
    st = _store(fid)
    cp = st.begin("c", "t", "agente")
    st.write(cp, "a.txt", b"dos\n")
    r = c.post(f"/api/code/folders/{fid}/changes/{cp}/review", headers=h, json={"path": "a.txt", "action": "accept"}).json()
    assert "autocommit" not in r
    assert "andromeda/" not in sh(repo, "branch", "--list")


def test_commit_por_cambio_aprobado_sin_tocar_el_trabajo_de_la_persona(cliente, repo):
    c, h, fid = cliente
    head0 = sh(repo, "rev-parse", "HEAD").strip()
    (repo / "b.txt").write_text("b editado a mano sin commit\n")       # trabajo humano sin commit
    sh(repo, "add", "b.txt")                                            # …e incluso en el índice
    r = c.put(f"/api/code/folders/{fid}/autocommit", headers=h, json={"enabled": True})
    assert r.status_code == 200 and r.json()["enabled"] and r.json()["push"] is False
    rama = r.json()["branch"]
    assert rama.startswith("andromeda/auto-")
    from app.routes.code import _store
    st = _store(fid)
    cp = st.begin("c", "t", "agente")
    st.write(cp, "a.txt", b"dos\n")
    st.write(cp, "nuevo.txt", b"nuevo\n")
    base = f"/api/code/folders/{fid}/changes/{cp}/review"
    ra = c.post(base, headers=h, json={"path": "a.txt", "action": "accept"}).json()
    rn = c.post(base, headers=h, json={"path": "nuevo.txt", "action": "accept"}).json()
    assert ra["autocommit"]["ok"] and rn["autocommit"]["ok"]
    log = sh(repo, "log", "--format=%s", rama).splitlines()
    assert log[:3] == ["andromeda: crea nuevo.txt", "andromeda: modifica a.txt", "inicial"]   # un commit por cambio aprobado
    assert _show(repo, rama, "a.txt") == "dos\n" and _show(repo, rama, "nuevo.txt") == "nuevo\n"
    assert _show(repo, rama, "b.txt") == "be\n"                         # lo humano sin commit NO se mezcla
    # la persona sigue exactamente donde estaba
    assert sh(repo, "rev-parse", "--abbrev-ref", "HEAD").strip() == "main"
    assert sh(repo, "rev-parse", "HEAD").strip() == head0
    assert sh(repo, "diff", "--cached", "--name-only").split() == ["b.txt"]
    assert (repo / "b.txt").read_text() == "b editado a mano sin commit\n"
    # cada commit es revertible con git sin conflicto
    with_tmp = repo.parent / "wt-check"
    sh(repo, "worktree", "add", "-q", str(with_tmp), rama)
    sh(with_tmp, "revert", "--no-edit", "HEAD")
    assert not (with_tmp / "nuevo.txt").exists()
    sh(repo, "worktree", "remove", "--force", str(with_tmp))


def test_deshacer_en_andromeda_deja_commit_de_deshacer_coherente(cliente, repo):
    c, h, fid = cliente
    rama = c.put(f"/api/code/folders/{fid}/autocommit", headers=h, json={"enabled": True}).json()["branch"]
    from app.routes.code import _store
    st = _store(fid)
    cp = st.begin("c", "t", "agente")
    st.write(cp, "a.txt", b"dos\n")
    st.write(cp, "n.txt", b"n\n")
    base = f"/api/code/folders/{fid}/changes/{cp}/review"
    c.post(base, headers=h, json={"path": "a.txt", "action": "accept"})
    c.post(base, headers=h, json={"path": "n.txt", "action": "accept"})
    r = c.post(base, headers=h, json={"path": "a.txt", "action": "reject"}).json()
    assert r["autocommit"]["ok"] and (repo / "a.txt").read_text() == "uno\n"
    assert _show(repo, rama, "a.txt") == "uno\n"                        # git y disco coinciden
    assert sh(repo, "log", "-1", "--format=%s", rama).strip() == "andromeda: deshace a.txt"
    # volver al punto anterior al turno deshace lo que quedaba con commit (n.txt)
    rw = c.post(f"/api/code/folders/{fid}/rewind/{cp}", headers=h, json={}).json()
    assert rw["success"] and not (repo / "n.txt").exists()
    assert rw["autocommit"]["ok"] and _show(repo, rama, "n.txt") is None
    # la historia nunca se reescribe: los commits anteriores siguen en la rama
    assert len(sh(repo, "log", "--format=%H", rama).split()) == 5


def test_rechazar_lo_que_nunca_tuvo_commit_no_crea_commits(cliente, repo):
    c, h, fid = cliente
    rama = c.put(f"/api/code/folders/{fid}/autocommit", headers=h, json={"enabled": True}).json()["branch"]
    from app.routes.code import _store
    st = _store(fid)
    cp = st.begin("c", "t", "agente")
    st.write(cp, "a.txt", b"dos\n")
    r = c.post(f"/api/code/folders/{fid}/changes/{cp}/review", headers=h, json={"path": "a.txt", "action": "reject"}).json()
    assert "autocommit" not in r
    assert sh(repo, "log", "--format=%s", rama).split("\n")[0] == "inicial"


def test_edicion_humana_posterior_no_se_cuela_en_el_commit(cliente, repo):
    c, h, fid = cliente
    rama = c.put(f"/api/code/folders/{fid}/autocommit", headers=h, json={"enabled": True}).json()["branch"]
    from app.routes.code import _store
    st = _store(fid)
    cp = st.begin("c", "t", "agente")
    st.write(cp, "a.txt", b"agente\n")
    (repo / "a.txt").write_text("agente\nlinea de la persona\n")
    r = c.post(f"/api/code/folders/{fid}/changes/{cp}/review", headers=h, json={"path": "a.txt", "action": "accept"}).json()
    assert r["autocommit"]["human_changes_excluded"] is True
    assert _show(repo, rama, "a.txt") == "agente\n"


def test_no_se_adueña_de_una_rama_existente_ni_de_carpetas_sin_git(cliente, repo, tmp_path):
    c, h, fid = cliente
    sh(repo, "branch", "andromeda/auto-proy")                           # rama de la persona con ese nombre
    r = c.put(f"/api/code/folders/{fid}/autocommit", headers=h, json={"enabled": True})
    assert r.status_code == 409 and r.json()["error_key"] == "err.autocommit_branch_exists"
    assert c.put(f"/api/code/folders/{fid}/autocommit", headers=h, json={"enabled": "si"}).status_code == 400
    nogit = tmp_path / "nogit"
    nogit.mkdir()
    r2 = c.post("/api/code/folders", headers=h, json={"path": str(nogit)}).json()
    fid2 = r2.get("id") or r2["folder"]["id"]
    r3 = c.put(f"/api/code/folders/{fid2}/autocommit", headers=h, json={"enabled": True})
    assert r3.status_code == 400 and r3.json()["error_key"] == "err.autocommit_not_repo"


def test_desactivar_conserva_rama_y_nunca_hay_push(cliente, repo):
    c, h, fid = cliente
    rama = c.put(f"/api/code/folders/{fid}/autocommit", headers=h, json={"enabled": True}).json()["branch"]
    r = c.put(f"/api/code/folders/{fid}/autocommit", headers=h, json={"enabled": False}).json()
    assert r["enabled"] is False and rama in sh(repo, "branch", "--list")
    from app.code import autocommit
    src = inspect.getsource(autocommit)
    import re
    usados = set(re.findall(r'git\.run\([^,]+,\s*\["([a-z-]+)"', src))
    assert usados and usados <= {"rev-parse", "update-ref", "read-tree", "update-index", "hash-object", "write-tree", "commit-tree"}
