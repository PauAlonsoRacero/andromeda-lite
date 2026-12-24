"""Fase 0.6 — instalador: elección de Python, aviso con >= 3.14 y comprobación de imports."""
import importlib.util
import os
import stat
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SH = ROOT / "scripts/pick_python.sh"


def _falso(carpeta: Path, nombre: str, version: str):
    f = carpeta / nombre
    f.write_text(f'#!/bin/sh\ncase "$*" in\n *platform*) echo {version};;\n *"version_info >= (3, 14)"*) '
                 f'{"exit 0" if version.startswith("3.14") else "exit 1"};;\n *) exit 0;;\nesac\n')
    f.chmod(f.stat().st_mode | stat.S_IEXEC)


def _pick(path_dir: Path, **env) -> dict:
    out = subprocess.run(["/bin/sh", "-c", f'. "{SH}"; echo "$PY|$PY_VERSION|$PY_WARN"'], capture_output=True, text=True,
                         env={"PATH": f"{path_dir}:/usr/bin:/bin", **env}, cwd=ROOT)
    py, ver, warn = (out.stdout.strip().split("|") + ["", "", ""])[:3]
    return {"py": py, "ver": ver, "warn": warn, "rc": out.returncode}


def test_prefiere_3_13_aunque_python3_sea_3_14(tmp_path):
    _falso(tmp_path, "python3", "3.14.4")
    _falso(tmp_path, "python3.13", "3.13.5")
    r = _pick(tmp_path)
    assert r["py"] == "python3.13" and r["ver"] == "3.13.5" and r["warn"] == ""


def test_avisa_si_solo_hay_3_14(tmp_path):
    _falso(tmp_path, "python3", "3.14.4")
    # En esta máquina puede existir un python3.13 real en /usr/bin: se usa un PATH sin él.
    out = subprocess.run(["/bin/sh", "-c", f'PATH="{tmp_path}"; . "{SH}"; echo "$PY|$PY_WARN"'], capture_output=True, text=True, cwd=ROOT,
                         env={"PATH": str(tmp_path)})
    py, warn = out.stdout.strip().split("|", 1)
    assert py == "python3" and "python@3.13" in warn


def test_variable_python_manda(tmp_path):
    _falso(tmp_path, "mipython", "3.12.1")
    _falso(tmp_path, "python3.13", "3.13.5")
    assert _pick(tmp_path, PYTHON="mipython")["py"] == "mipython"


def test_check_imports_separa_faltas():
    spec = importlib.util.spec_from_file_location("ci", ROOT / "scripts/check_imports.py")
    ci = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ci)
    assert ci.missing(["os", "modulo_que_no_existe_xyz"]) == ["modulo_que_no_existe_xyz"]
    assert os.access(ROOT / "scripts/check_imports.py", os.X_OK)
