"""1.4 §7 — Code: estado/diff de git y worktrees, con git real sobre repositorios temporales."""
import shutil
import subprocess
import sys

import pytest

from app.code import git as cg
from tests.test_agent_loop import _client

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git no instalado")


def G(cwd, *a):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *a], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    r = tmp_path / "repo"
    r.mkdir()
    G(r, "init", "-q", "-b", "main")
    (r / "a.txt").write_text("uno\n")
    G(r, "add", "."); G(r, "commit", "-qm", "inicial")
    return r


def test_estado_y_diff(repo):
    (repo / "a.txt").write_text("uno\ndos\n")
    (repo / "nuevo.txt").write_text("x")
    s = cg.status(repo)
    assert s["repo"] and s["branch"] == "main"
    assert {f["path"] for f in s["files"]} == {"a.txt", "nuevo.txt"} and "+dos" in s["diff"]


def test_carpeta_sin_repo(tmp_path):
    d = tmp_path / "x"
    d.mkdir()
    assert cg.status(d) == {"repo": False}


def test_nombres_validos():
    for ok in ("feature-1", "a.b_c", "x"):
        assert cg.valid_name(ok)
    for mal in ("", "-x", "a/b", "a b", "../x", "x" * 50, "a;rm", "x.lock", "a..b", "$(id)"):
        assert not cg.valid_name(mal), mal


def test_worktree_ciclo_completo(repo):
    dest = cg.create_worktree(repo, "prueba")
    assert dest.name == "repo-wt-prueba" and (dest / "a.txt").exists()
    ws = cg.list_worktrees(repo)
    assert len(ws) == 2 and ws[1]["branch"] == "andromeda/prueba"
    with pytest.raises(cg.GitError):
        cg.create_worktree(repo, "prueba")                       # ya existe
    cg.remove_worktree(repo, dest)
    assert not dest.exists() and len(cg.list_worktrees(repo)) == 1


def test_no_quita_el_arbol_principal_ni_ajenos(repo, tmp_path):
    with pytest.raises(cg.GitError):
        cg.remove_worktree(repo, repo)
    otro = tmp_path / "otro"
    otro.mkdir()
    with pytest.raises(cg.GitError):
        cg.remove_worktree(repo, otro)


def test_quitar_con_cambios_exige_force(repo):
    dest = cg.create_worktree(repo, "sucio")
    (dest / "a.txt").write_text("cambiado\n")
    with pytest.raises(cg.GitError):
        cg.remove_worktree(repo, dest)
    assert dest.exists()
    cg.remove_worktree(repo, dest, force=True)
    assert not dest.exists()


def test_rama_base_invalida(repo):
    for mal in ("--upload-pack=x", "a..b", "a b", "-x"):
        with pytest.raises(cg.GitError):
            cg.create_worktree(repo, "b1", mal)


def test_los_hooks_del_repositorio_no_se_ejecutan(repo, tmp_path):
    if sys.platform == "win32":
        pytest.skip("hooks de shell")
    marca = tmp_path / "ejecutado"
    hook = repo / ".git" / "hooks" / "post-checkout"
    hook.write_text(f"#!/bin/sh\ntouch {marca}\n")
    hook.chmod(0o755)
    cg.create_worktree(repo, "h")
    assert not marca.exists()


def test_api_worktrees_y_git(repo, tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as c:
        assert c.get("/api/code/git").json()["available"] is True
        fid = c.post("/api/code/folders", json={"path": str(repo)}).json()["id"]
        (repo / "a.txt").write_text("uno\nmás\n")
        st = c.get(f"/api/code/folders/{fid}/git").json()
        assert st["repo"] and "+más" in st["diff"]
        wt = c.post(f"/api/code/folders/{fid}/worktrees", json={"name": "feat"}).json()
        assert wt["parent"] == fid and wt["path"].endswith("repo-wt-feat")
        assert {f["id"] for f in c.get("/api/code/folders").json()["folders"]} >= {fid, wt["id"]}
        assert len(c.get(f"/api/code/folders/{fid}/worktrees").json()["worktrees"]) == 2
        assert c.post(f"/api/code/folders/{fid}/worktrees", json={"name": "../mal"}).status_code == 400
        assert c.delete(f"/api/code/folders/{fid}/worktree").status_code == 400            # no es un worktree
        assert c.request("DELETE", f"/api/code/folders/{wt['id']}/worktree", json={}).json() == {"removed": True}
        assert not (tmp_path / "repo-wt-feat").exists()
        assert [f["id"] for f in c.get("/api/code/folders").json()["folders"]] == [fid]
