"""CC-32 · aislamiento de worktree: una edición o `git -C` hacia el checkout principal desde una sesión aislada se rechaza,
con el motivo y cómo reescribir. Sin red; solo temporales (estructura de worktree creada a mano + una prueba con git real si existe)."""
import shutil
import subprocess

import pytest

from app.agent.permissions import PermissionEngine
from app.agent.tools import Tool, default_registry
from app.core import policy_decl
from app.core import worktree_guard as wg
from app.core.workspace import Workspace


@pytest.fixture
def layout(tmp_path):
    main = tmp_path / "repo"
    (main / ".git" / "worktrees" / "wt1").mkdir(parents=True)
    (main / ".git" / "worktrees" / "wt1" / "commondir").write_text("../..\n")
    (main / "src").mkdir()
    (main / "src" / "app.py").write_text("x=1\n")
    sess = tmp_path / "repo-wt-x"
    sess.mkdir()
    (sess / ".git").write_text(f"gitdir: {main}/.git/worktrees/wt1\n")
    (sess / "src").mkdir()
    return main.resolve(), sess.resolve()


def engine(sess):
    reg = default_registry()
    reg.register(Tool("run_command", "ejecuta", {"type": "object", "properties": {}}, lambda c, a: "x"))
    e = PermissionEngine(reg, Workspace(root=sess), mode="accept_edits")
    e._decl = policy_decl.DeclPolicy.from_dict({})
    return e


def test_detecta_el_principal(layout):
    main, sess = layout
    assert wg.main_root_of(sess) == main
    assert wg.main_root_of(main) is None                      # el principal no es un worktree enlazado
    g = wg.for_workspace(sess)
    assert g and g.main == main and g.session == sess


def test_edicion_al_principal_se_rechaza_con_motivo(layout):
    main, sess = layout
    e = engine(sess)
    for ruta in (str(main / "src" / "app.py"), "../repo/src/app.py", "src/../../repo/src/app.py"):
        d = e.decide("write_file", {"path": ruta, "content": "x"})
        assert d.action == "deny" and "checkout principal" in d.reason and "RELATIVAS" in d.reason, ruta
    assert e.decide("write_file", {"path": "src/ok.py", "content": "x"}).action == "allow"      # lo de la sesión sigue funcionando


def test_copy_desde_el_principal_es_lectura_y_hacia_el_principal_no(layout):
    main, sess = layout
    e = engine(sess)
    assert "checkout principal" not in e.decide("copy", {"src": str(main / "src" / "app.py"), "dst": "src/copia.py"}).reason
    d = e.decide("copy", {"src": "src/a.py", "dst": str(main / "src" / "b.py")})
    assert d.action == "deny" and "checkout principal" in d.reason
    d = e.decide("move", {"src": str(main / "src" / "app.py"), "dst": "src/m.py"})
    assert d.action == "deny"                                   # mover = borrar en el principal


@pytest.mark.parametrize("orden", [
    "git -C {main} status",
    "git -C ../repo log",
    "git --git-dir={main}/.git status",
    "git --git-dir {main}/.git --work-tree {main} diff",
    "GIT_DIR={main}/.git git status",
    "GIT_WORK_TREE={main} git checkout .",
    "env GIT_DIR={main}/.git git status",
    "export GIT_DIR={main}/.git && git status",
    "cd {main} && git status",
    "cd ../repo; git commit -am x",
    "pushd {main} && ls",
    "ls | (cd {main} && touch x)",
    "sh -c 'git -C {main} reset --hard'",
    "bash -c \"cd {main} && git add .\"",
    "git -C $PRINCIPAL status",
    "cd $(dirname $PWD)/repo && git status",
    "git -C '{main}",
])
def test_ordenes_hacia_el_principal_o_no_verificables_se_rechazan(layout, orden):
    main, sess = layout
    d = engine(sess).decide("run_command", {"command": orden.format(main=main)})
    assert d.action == "deny", orden
    assert "sesión aislada" in d.reason


@pytest.mark.parametrize("orden", [
    "git status",
    "git -C . log --oneline",
    "git -C src diff",
    "cd src && git status",
    "git -c core.pager=cat log",
    "GIT_AUTHOR_NAME=x git commit -m a",
    "ls ../",
    "echo hola > salida.txt",
])
def test_ordenes_dentro_de_la_sesion_pasan_por_la_politica_normal(layout, orden):
    main, sess = layout
    d = engine(sess).decide("run_command", {"command": orden})
    assert "sesión aislada" not in d.reason


def test_fuera_de_un_worktree_no_cambia_nada(tmp_path):
    root = tmp_path / "plano"
    root.mkdir()
    e = engine(root.resolve())
    assert wg.for_workspace(root) is None
    d = e.decide("run_command", {"command": "git -C /otro status"})
    assert "sesión aislada" not in d.reason


def test_subagente_con_el_mismo_motor_tambien_queda_cubierto(layout):
    """Los subagentes comparten `engine` (agent/subagents.py): la misma decisión se aplica."""
    main, sess = layout
    e = engine(sess)
    assert e.decide("edit_file", {"path": str(main / "src" / "app.py"), "find": "1", "replace": "2"}).action == "deny"


@pytest.mark.skipif(not shutil.which("git"), reason="sin git")
def test_con_git_real(tmp_path):
    repo = tmp_path / "real"
    repo.mkdir()
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
           "HOME": str(tmp_path), "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"}

    def git(*a, cwd=repo):
        return subprocess.run(["git", *a], cwd=cwd, env=env, check=True, capture_output=True, text=True, timeout=30)
    git("init", "-q")
    (repo / "f.txt").write_text("a")
    git("add", "."), git("commit", "-qm", "i")
    wt = tmp_path / "real-wt-a"
    git("worktree", "add", "-q", "-b", "andromeda/a", str(wt))
    g = wg.for_workspace(wt)
    assert g is not None and g.main == repo.resolve()
    e = engine(wt.resolve())
    assert e.decide("run_command", {"command": f"git -C {repo} status"}).action == "deny"
    assert e.decide("write_file", {"path": str(repo / "f.txt"), "content": "z"}).action == "deny"
