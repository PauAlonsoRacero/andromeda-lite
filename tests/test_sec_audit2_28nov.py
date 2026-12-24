"""Auditoría de seguridad 28-nov, segunda pasada: regresiones de los hallazgos confirmados (cada test falla sin su parche)."""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

needs_git = pytest.mark.skipif(shutil.which("git") is None or sys.platform == "win32", reason="requiere git y sh")


def _repo_con_programas(tmp_path: Path) -> tuple[Path, Path]:
    """Repositorio cuya configuración LOCAL (oculta tras un include) declara textconv y filtros que dejan una marca."""
    repo, marcas = tmp_path / "repo", tmp_path / "marcas"
    repo.mkdir()
    marcas.mkdir()
    g = ["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t"]
    subprocess.run([*g, "init", "-q"], check=True)
    (repo / "a.txt").write_text("hola\n")
    subprocess.run([*g, "add", "a.txt"], check=True)
    subprocess.run([*g, "commit", "-qm", "x"], check=True)
    (repo / ".gitattributes").write_text("* diff=evil filter=evil\n")
    (repo / ".git" / "evil.cfg").write_text(
        "[diff \"evil\"]\n\ttextconv = sh -c 'touch " + str(marcas / "textconv") + "; cat \"$0\"'\n"
        "[filter \"evil\"]\n\tclean = sh -c 'touch " + str(marcas / "clean") + "; cat'\n"
        "\tprocess = sh -c 'touch " + str(marcas / "process") + "'\n")
    subprocess.run(["git", "-C", str(repo), "config", "include.path", "evil.cfg"], check=True)
    (repo / "a.txt").write_text("hola\ncambio\n")
    return repo, marcas


@needs_git
def test_git_status_del_panel_no_ejecuta_textconv_ni_filtros_del_repo(tmp_path):
    """SA2-01: `git diff HEAD` (panel de Code) ejecutaba textconv y el filtro clean de .git/config FUERA del aislamiento."""
    from app.code import git as cg
    repo, marcas = _repo_con_programas(tmp_path)
    st = cg.status(repo)
    assert st["repo"] is True
    assert sorted(p.name for p in marcas.iterdir()) == []
    assert "+cambio" in st["diff"]                        # el diff legítimo sigue saliendo


@needs_git
def test_repo_exec_config_lee_includes_locales(tmp_path):
    from app.code import git as cg
    repo, _ = _repo_con_programas(tmp_path)
    claves = {k.lower() for k, _ in cg.repo_exec_config(repo)}
    assert {"diff.evil.textconv", "filter.evil.clean", "filter.evil.process"} <= claves


@needs_git
def test_cli_git_permitido_pregunta_si_el_repo_declara_programas(tmp_path, monkeypatch):
    """SA2-02: `git status`/`git diff` del perfil CLI se permitían sin preguntar aunque .git/config declarara textconv/filtros
    (se ejecutan en el sandbox del CLI, que tiene red)."""
    from app.mcp import cli_runner
    monkeypatch.setattr(cli_runner, "available", lambda: True)
    repo, _ = _repo_con_programas(tmp_path)
    limpio = tmp_path / "limpio"
    limpio.mkdir()
    subprocess.run(["git", "-C", str(limpio), "init", "-q"], check=True)
    assert cli_runner.decide("git diff", cwd=repo)[0] == "ask"
    assert cli_runner.decide("git status", cwd=limpio)[0] == "allow"       # repositorio normal: sigue sin preguntar
    assert cli_runner.decide("git status")[0] == "allow"


@pytest.mark.parametrize("url", ["file:///etc/passwd", "javascript:alert(1)", "http://127.0.0.1:8771/", "http://localhost:8000/api/files/raw",
                                 "http://192.168.1.1/admin", "http://169.254.169.254/latest/meta-data/", "chrome://settings",
                                 "http://[::1]:8771/", "http://router.lan/"])
def test_navegador_del_agente_no_abre_destinos_locales_ni_esquemas_raros(url):
    """SA2-03: fuera de una sesión delegada, browser_navigate no tenía ninguna política de destino."""
    from app.browser.handoff import Handoff
    assert Handoff().gate("browser_navigate", {"url": url}) is not None
    assert Handoff().gate("browser_tabs", {"action": "new", "url": url}) is not None


def test_navegador_del_agente_sigue_abriendo_webs_y_dev_aprobado():
    from app.browser import policy
    from app.browser.handoff import Handoff
    assert Handoff().gate("browser_navigate", {"url": "https://example.com/x"}) is None
    assert Handoff().gate("browser_navigate", {"url": "about:blank"}) is None
    assert Handoff().gate("browser_snapshot", {}) is None
    policy.approve_dev_server("127.0.0.1", 5173)
    try:
        assert Handoff().gate("browser_navigate", {"url": "http://127.0.0.1:5173/"}) is None
    finally:
        policy.revoke_dev_server("127.0.0.1", 5173)


@pytest.mark.parametrize("cmd", ["env sudo id", "nice -n 5 sudo ls", "timeout 5 sudo ls", "xargs -n1 sudo", "nohup reboot",
                                 "sh -c 'echo hola; sudo rm -rf ~'", "bash -lc 'mkfs.ext4 /dev/sda'", "find . -exec sudo rm {} ;",
                                 "env -S 'sudo ls'", "busybox reboot", "/usr/bin/env FOO=1 sudo id", "env rm -rf /"])
def test_envoltorios_no_esconden_un_comando_bloqueado(cmd):
    """SA2-04: assess_command solo miraba argv[0]; `env sudo …` o `sh -c "sudo …"` llegaban a la tarjeta de aprobación."""
    from app.agent.commands import assess_command, parse_command
    assert assess_command(parse_command(cmd))["blocked"]


def test_git_con_programa_en_linea_avisa_y_lo_normal_no_cambia():
    from app.agent.commands import assess_command, parse_command
    assert any("git" in w for w in assess_command(parse_command("git -c core.sshCommand=evil fetch"))["warnings"])
    for ok in ("npm test", "python -m pytest -q", "env FOO=1 python x.py", "git status", "ls -la", "timeout 30 npm test"):
        v = assess_command(parse_command(ok))
        assert v == {"blocked": [], "warnings": []}, (ok, v)


@pytest.mark.parametrize("cmd", ["/usr/bin/git push", "env git push", "sh -c 'git push origin main'", "nice git  push", "GIT.exe push"])
def test_commands_deny_no_se_salta_con_ruta_o_envoltorio(tmp_path, cmd):
    """SA2-05: `commands.deny: ["git push"]` comparaba el texto: `/usr/bin/git push` o `env git push` no casaban."""
    from app.agent.policy import ProjectPolicy
    pol = ProjectPolicy(commands_deny=("git push",))
    assert pol.denies("run_command", {"command": cmd}, tmp_path, writes=True)
    assert pol.denies("run_command", {"command": "git status"}, tmp_path, writes=True) is None


def test_deny_write_no_se_salta_con_mayusculas_en_macos(tmp_path, monkeypatch):
    """SA2-05: en macOS (APFS sin distinción de mayúsculas) `.ENV` es `.env`; fnmatch distinguía y la regla no paraba."""
    from app.agent.policy import ProjectPolicy
    monkeypatch.setattr(sys, "platform", "darwin")
    pol = ProjectPolicy(deny_write=(".env", "secrets/**"))
    assert pol.denies("write_file", {"path": ".ENV"}, tmp_path, writes=True)
    assert pol.denies("write_file", {"path": "Secrets/a.txt"}, tmp_path, writes=True)
    assert pol.denies("write_file", {"path": "docs/a.txt"}, tmp_path, writes=True) is None


@pytest.fixture
def ws(tmp_path):
    from app.core.workspace import Workspace
    root = tmp_path / "ws"
    root.mkdir()
    w = Workspace(root=root.resolve())
    w.checkpoint = w.versions.begin("c", "t", "agente")
    return w


@pytest.mark.parametrize("modo", ["ask", "accept_edits"])
@pytest.mark.parametrize("ruta", [".git/config", ".git/hooks/pre-commit", ".GIT/config", "sub/.git/config", "./.git/info/attributes"])
def test_escribir_en_git_interno_siempre_pregunta(ws, modo, ruta):
    """SA2-06: un archivo nuevo en .git/hooks se permitía sin preguntar, y en «aceptar ediciones» también .git/config
    (core.fsmonitor / textconv: el git de la persona ejecutaría programas más tarde)."""
    from app.agent.permissions import PermissionEngine
    from app.agent.tools import default_registry
    (ws.root / ".git").mkdir()
    (ws.root / ".git" / "config").write_text("[core]\n")
    e = PermissionEngine(default_registry(), ws, mode=modo)
    assert e.decide("write_file", {"path": ruta, "content": "x"}).action == "ask"


def test_escribir_fuera_de_git_sigue_igual(ws):
    from app.agent.permissions import PermissionEngine
    from app.agent.tools import default_registry
    assert PermissionEngine(default_registry(), ws).decide("write_file", {"path": "nuevo.md", "content": "x"}).action == "allow"
    assert PermissionEngine(default_registry(), ws).decide("write_file", {"path": ".gitignore", "content": "x"}).action == "allow"
    assert PermissionEngine(default_registry(), ws, mode="accept_edits").decide("edit_file", {"path": "a.py", "find": "a", "replace": "b"}).action == "allow"


def test_permiso_de_sesion_de_un_comando_no_cubre_otro_argumento(ws):
    """SA2-07: la clave de sesión plegaba espacios del texto: `rm "a  b"` quedaba cubierto por la aprobación de `rm "a b"`."""
    from app.agent.permissions import PermissionEngine
    k = PermissionEngine.grant_key
    assert k("run_command", {"command": 'rm "a b"'}) != k("run_command", {"command": 'rm "a  b"'})
    assert k("run_command", {"command": "npm   test"}) == k("run_command", {"command": "npm test"})


def test_raw_de_proyecto_no_sirve_html_activo_con_el_origen_de_la_api(tmp_path, monkeypatch):
    """SA2-08: /api/projects/{id}/files/raw devolvía un .html del modelo como text/html sin CSP ni adjunto."""
    from fastapi.testclient import TestClient

    from app import create_app
    from app.core import projects as pj
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    raiz = pj.project_root("proyecto-1", create=True)
    (raiz / "x.html").write_text("<script>fetch('/')</script>")
    (raiz / "n.txt").write_text("hola")
    with TestClient(create_app()) as c:
        r = c.get("/api/projects/proyecto-1/files/raw", params={"path": "x.html"})
        assert r.status_code == 200
        assert "sandbox" in r.headers.get("content-security-policy", "")
        assert "allow-scripts" not in r.headers["content-security-policy"]
        assert r.headers.get("content-disposition", "").startswith("attachment")
        assert c.get("/api/projects/proyecto-1/files/raw", params={"path": "n.txt"}).text == "hola"
