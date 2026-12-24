"""AD4 GP-02: el plan declara para qué entorno se instala y no mezcla rutas. SIMULADO: Windows y WSL reales quedan BLOQUEADOS."""
import base64
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.core import install_env as ie  # noqa: E402

WSL_VER = "Linux version 5.15.153.1-microsoft-standard-WSL2 (root@x) (gcc)"
CASOS = {
    "windows": dict(platform="win32", environ={"APPDATA": r"C:\Users\p\AppData\Roaming"}, proc_version="", home="C:/Users/p"),
    "wsl": dict(platform="linux", environ={"WSL_DISTRO_NAME": "Ubuntu", "XDG_DATA_HOME": "/home/p/.local/share"}, proc_version=WSL_VER, home="/home/p"),
    "macos": dict(platform="darwin", environ={}, proc_version="", home="/Users/p"),
    "linux": dict(platform="linux", environ={}, proc_version="Linux version 6.8.0-generic", home="/home/p"),
}


@pytest.mark.parametrize("name", list(CASOS))
def test_detecta_el_entorno_por_senales(name):
    assert ie.install_env(**CASOS[name])["env"] == name


def test_wsl_por_cualquiera_de_sus_senales():
    for kw in ({"environ": {"WSL_INTEROP": "/run/WSL/1"}, "proc_version": "x"}, {"environ": {}, "proc_version": "...Microsoft..."}):
        assert ie.detect_env(platform="linux", **kw)[0] == "wsl"
    assert ie.detect_env(platform="linux", environ={}, proc_version="Linux version 6")[0] == "linux"


def test_rutas_de_configuracion_por_entorno_sin_mezclar():
    d = {n: ie.install_env(**kw) for n, kw in CASOS.items()}
    assert d["windows"]["data_dir"].replace("\\", "/").endswith("AppData/Roaming/Andromeda") or "AppData" in d["windows"]["data_dir"]
    assert d["macos"]["data_dir"].startswith("/Users/p/Library/Application Support")
    assert d["wsl"]["data_dir"].startswith("/home/p/.local/share") and "/mnt/" not in d["wsl"]["data_dir"]
    assert d["wsl"]["data_dir"] != d["windows"]["data_dir"] and d["wsl"]["distro"] == "Ubuntu" and "Ubuntu" in d["wsl"]["label"]


def test_wsl_no_toca_windows_y_viceversa():
    wsl, win = ie.install_env(**CASOS["wsl"]), ie.install_env(**CASOS["windows"])
    for p in (r"C:\Users\p\AppData\Roaming\Andromeda\x.json", "/mnt/c/Users/p/AppData/x", r"\\wsl$\Ubuntu\home\p\x"):
        assert ie.check_path(wsl, p)[0] is False
    assert ie.check_path(wsl, "/home/p/.local/share/Andromeda/x")[0] is True
    assert ie.check_path(win, r"\\wsl$\Ubuntu\home\p\x")[0] is False and ie.check_path(win, "/home/p/x")[0] is False
    assert ie.check_path(win, r"C:\Users\p\AppData\Roaming\Andromeda\x")[0] is True


def test_el_plan_de_install_tx_indica_el_entorno_y_no_mezcla(tmp_path):
    from app.core import install_tx
    info = ie.install_env(**CASOS["wsl"])
    env = {**ie.plan_env(info), "scope_root": str(tmp_path / "wsl_root"), "persist": False}
    comp = {"kind": "skill", "id": "demo", "source": "t", "version": "1", "sha256": "", "trust": "local",
            "files": [{"path": "skills/demo/SKILL.md", "content_b64": base64.b64encode(b"---\nname: demo\ndescription: x\n---\n").decode()}]}
    plan = ie.annotate_plan(install_tx.plan([comp], "user", env), info)
    assert plan["install_env"]["env"] == "wsl" and "WSL" in plan["install_env"]["text"] and plan["install_env"]["path_mismatches"] == []
    assert not (tmp_path / "wsl_root").exists() or not any((tmp_path / "wsl_root").rglob("*"))          # planificar no escribe
    malo = ie.annotate_plan({"root": "/mnt/c/Users/p", "components": [{"id": "x", "files": [{"path": r"C:\a\b"}]}]}, info)
    assert len(malo["install_env"]["path_mismatches"]) == 2


def test_plan_env_usa_la_raiz_del_entorno_detectado():
    assert ie.plan_env(ie.install_env(**CASOS["macos"]))["scope_root"].startswith("/Users/p/Library")
    assert ie.plan_env(ie.install_env(**CASOS["wsl"]))["install_env"] == "wsl"
