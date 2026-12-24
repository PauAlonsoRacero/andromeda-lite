"""1.4 §7 — selector de carpeta nativo: respaldo del servidor (osascript/zenity/PowerShell) y método de pywebview."""
import subprocess
import sys
import types

import pytest

from app.code import picker
from tests.test_agent_loop import _client


def R(code=0, out="", err=""):
    return lambda *a, **k: subprocess.CompletedProcess(a[0], code, out, err)


def test_comando_por_plataforma():
    assert picker.command_for("darwin")[0] == "/usr/bin/osascript" and "choose folder" in picker.command_for("darwin")[2]
    assert picker.command_for("win32")[0] == "powershell" and "FolderBrowserDialog" in picker.command_for("win32")[-1]
    assert picker.command_for("linux", which=lambda n: "/usr/bin/zenity" if n == "zenity" else None)[0] == "zenity"
    assert picker.command_for("linux", which=lambda n: "/usr/bin/kdialog" if n == "kdialog" else None)[0] == "kdialog"
    assert picker.command_for("linux", which=lambda n: None) is None


def test_ruta_elegida_en_macos_sin_barra_final():
    r = picker.pick("darwin", run=R(0, "/Users/pau/proyecto/\n"))
    assert r == {"path": "/Users/pau/proyecto", "cancelled": False, "error": ""}


def test_cancelar_no_es_un_error():
    assert picker.pick("darwin", run=R(1, "", "execution error: User canceled. (-128)"))["cancelled"] is True
    assert picker.pick("linux", run=R(1), which=lambda n: "/x")["cancelled"] is True


def test_errores_reales_se_informan():
    r = picker.pick("darwin", run=R(2, "", "algo raro"))
    assert r["path"] is None and not r["cancelled"] and "algo raro" in r["error"]
    assert "no hay un selector" in picker.pick("linux", which=lambda n: None)["error"]

    def boom(*a, **k):
        raise OSError("sin permiso")
    assert "sin permiso" in picker.pick("darwin", run=boom)["error"]

    def lento(*a, **k):
        raise subprocess.TimeoutExpired("x", 1)
    assert picker.pick("darwin", run=lento)["cancelled"] is True


def test_salida_no_absoluta_se_descarta():
    assert picker.parse_output("relativa/x") is None and picker.parse_output("") is None
    assert picker.parse_output("C:\\Users\\Pau\\proyecto\\") == "C:\\Users\\Pau\\proyecto"
    assert picker.parse_output("/") == "/"


def test_endpoint(tmp_path, monkeypatch):
    monkeypatch.setattr(picker, "pick", lambda: {"path": "/tmp/x", "cancelled": False, "error": ""})
    with _client(tmp_path, monkeypatch) as c:
        assert c.post("/api/code/pick-folder").json()["path"] == "/tmp/x"


def _desktop():
    import importlib.util
    import os
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("desktop_mod", Path(__file__).resolve().parent.parent / "desktop.py")
    m = importlib.util.module_from_spec(spec)
    antes = dict(os.environ)
    try:
        spec.loader.exec_module(m)
    finally:
        os.environ.clear()
        os.environ.update(antes)
    return m


@pytest.mark.parametrize("nuevo", [True, False])
def test_pywebview_api_pick_folder(monkeypatch, nuevo):
    d = _desktop()
    fake = types.ModuleType("webview")
    if nuevo:
        fake.FileDialog = types.SimpleNamespace(FOLDER=2)      # pywebview ≥ 5.x
    else:
        fake.FOLDER_DIALOG = 20                                 # pywebview 4.x
    monkeypatch.setitem(sys.modules, "webview", fake)
    api = d.WindowApi()
    assert api.pick_folder() is None                            # sin ventana
    visto = []
    api._win = types.SimpleNamespace(create_file_dialog=lambda t: visto.append(t) or ("/Users/pau/p",))
    assert api.pick_folder() == "/Users/pau/p" and visto == [2 if nuevo else 20]
    api._win = types.SimpleNamespace(create_file_dialog=lambda t: None)
    assert api.pick_folder() is None
    api._win = types.SimpleNamespace(create_file_dialog=lambda t: (_ for _ in ()).throw(RuntimeError("x")))
    assert api.pick_folder() is None
