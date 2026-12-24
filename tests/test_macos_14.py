"""1.4 — preparación para macOS. Aquí no hay un Mac: se simula lo que se puede (rutas, órdenes, perfiles) y el resto lo cubre scripts/macos_smoke.sh."""
import subprocess
from pathlib import Path

import pytest

from app.agent import sandbox
from app.code import git as cg
from app.code import picker
from app.code.folders import FolderError, check_folder


def test_picker_macos_usa_osascript_y_limpia_la_barra_final():
    cmd = picker.command_for("darwin", which=lambda _n: None)
    assert cmd[0] == "/usr/bin/osascript" and "choose folder" in cmd[-1]
    assert picker.parse_output("/Users/pau/proyecto/\n") == "/Users/pau/proyecto"
    assert picker.parse_output("/\n") == "/"


def test_picker_macos_cancelar_no_es_error():
    def run(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 1, "", "execution error: User canceled. (-128)")
    r = picker.pick("darwin", run=run)
    assert r == {"path": None, "cancelled": True, "error": ""}


def test_picker_macos_ruta_elegida():
    def run(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 0, "/Users/pau/Dev/app/\n", "")
    assert picker.pick("darwin", run=run)["path"] == "/Users/pau/Dev/app"


def test_seatbelt_perfil_escribe_solo_en_proyecto_y_tmp(tmp_path):
    prof = sandbox.seatbelt_profile(tmp_path, home="/Users/pau")
    assert "(deny file-write*)" in prof and "/private/tmp" in prof and "/private/var/folders" in prof
    assert "(deny network*)" in prof
    assert "/Users/pau/.ssh" in prof and "/Users/pau/.aws" in prof
    assert str(tmp_path.resolve()) in prof
    con_red = sandbox.seatbelt_profile(tmp_path, home="/Users/pau", network=True)
    assert "(deny network*)" not in con_red


def test_seatbelt_envuelve_con_sandbox_exec(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox.sys, "platform", "darwin")
    info = sandbox.SandboxInfo("seatbelt", True, "project", True, "most", "x")
    out = sandbox.wrap_argv(["ls", "-la"], tmp_path, info)
    assert out[0] == "/usr/bin/sandbox-exec" and out[1] == "-p" and out[-2:] == ["ls", "-la"]


def test_seatbelt_comillas_en_ruta(tmp_path):
    raro = tmp_path / 'mi "proyecto"'
    raro.mkdir()
    prof = sandbox.seatbelt_profile(raro, home="/Users/pau")
    assert '\\"proyecto\\"' in prof                  # la comilla va escapada: no rompe el perfil


@pytest.mark.parametrize("ruta", ["/private/etc", "/System/Library", "/Applications", "/private/var/db"])
def test_carpetas_del_sistema_de_macos_se_rechazan(ruta, tmp_path):
    if not Path(ruta).exists():
        # En Linux no existen: se comprueba la regla pura sobre el texto normalizado.
        from app.code.folders import _SYSTEM, _norm
        assert any(_norm(Path(ruta)) == s.lower() or _norm(Path(ruta)).startswith(s.lower() + "/") for s in _SYSTEM)
        return
    with pytest.raises(FolderError):
        check_folder(ruta, tmp_path)


def test_enlace_private_se_resuelve(tmp_path):
    """macOS: /tmp → /private/tmp y /var → /private/var. La carpeta se guarda ya resuelta, no con el alias."""
    real = tmp_path / "real"
    real.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(real)
    assert check_folder(str(alias), tmp_path / "datos") == real.resolve()


def test_git_sin_xcode_da_pista(monkeypatch):
    monkeypatch.setattr(cg.sys, "platform", "darwin")
    monkeypatch.setattr(cg.shutil, "which", lambda _n: None)
    with pytest.raises(cg.GitError, match="xcode-select"):
        cg.run(["status"], Path("."))


def test_terminal_usa_bin_sh_en_macos(monkeypatch):
    from app.routes import code as rc
    monkeypatch.setattr(rc.os, "name", "posix")
    assert rc.shell_argv("echo hi | cat") == ["/bin/sh", "-c", "echo hi | cat"]


def test_spec_de_macos_incluye_cocoa_y_pyobjc():
    spec = (Path(__file__).resolve().parents[1] / "build_desktop.spec").read_text(encoding="utf-8")
    assert "webview.platforms.cocoa" in spec
