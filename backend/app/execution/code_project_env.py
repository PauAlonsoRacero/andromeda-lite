"""code/project_env.py — entorno de EJECUCIÓN de un proyecto: qué gestor usa, qué intérprete hay y cómo crear el venv (ENV-MLOPS-06).

Solo inspecciona archivos (rápido, sin red, sin ejecutar nada del proyecto) salvo `create_venv`, que lanza `python -m venv` /
`uv venv` SIN shell, con el entorno mínimo y tiempo máximo. NO instala dependencias: instalar necesita red y ejecuta código del
proyecto (setup.py, postinstall), así que se propone como comando (`suggested`) que pasa por el flujo de permisos de siempre.

`env_overlay(root)` devuelve las variables que hacen que un comando del proyecto use SU intérprete (`VIRTUAL_ENV`, `PATH` con el
bin del venv delante y `node_modules/.bin`). Reproducible: no hereda nada del entorno del usuario salvo lo que ya deja pasar
`commands.minimal_env()`.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess  # nosec B404
from pathlib import Path

VENV_NAMES = (".venv", "venv", "env")
_TIMEOUT_VENV = 120


class ProjectEnvError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _bin_dir(venv: Path) -> Path:
    return venv / ("Scripts" if os.name == "nt" else "bin")


def _python_in(venv: Path) -> Path | None:
    for name in (("python.exe",) if os.name == "nt" else ("python", "python3")):
        p = _bin_dir(venv) / name
        if p.is_file():
            return p
    return None


def find_venv(root: Path) -> Path | None:
    for n in VENV_NAMES:
        v = Path(root) / n
        if v.is_dir() and _python_in(v) and (v / "pyvenv.cfg").is_file():
            return v
    return None


def interpreter(root: Path) -> str | None:
    """Intérprete del proyecto (el del venv) o None si no hay venv."""
    v = find_venv(Path(root))
    p = _python_in(v) if v else None
    return str(p) if p else None


def _py_manager(root: Path) -> tuple[str, list[str]]:
    files = [f for f in ("uv.lock", "poetry.lock", "Pipfile", "pyproject.toml", "requirements.txt", "setup.py", "setup.cfg")
             if (root / f).is_file()]
    if (root / "uv.lock").is_file():
        return "uv", files
    if (root / "poetry.lock").is_file():
        return "poetry", files
    if "pyproject.toml" in files:
        try:
            txt = (root / "pyproject.toml").read_text(encoding="utf-8", errors="replace")[:200_000]
        except OSError:
            txt = ""
        if "[tool.poetry]" in txt:
            return "poetry", files
        if "[tool.uv" in txt:
            return "uv", files
    if "Pipfile" in files:
        return "pipenv", files
    return ("pip" if files else "none"), files


def _node_info(root: Path) -> dict:
    pj = root / "package.json"
    if not pj.is_file():
        return {"manager": "none"}
    try:
        data = json.loads(pj.read_text(encoding="utf-8", errors="replace")[:500_000])
    except ValueError:
        data = {}
    mgr = next((m for lock, m in (("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"), ("bun.lockb", "bun"), ("bun.lock", "bun"),
                                  ("package-lock.json", "npm")) if (root / lock).is_file()), "npm")
    scripts = data.get("scripts") if isinstance(data.get("scripts"), dict) else {}
    return {"manager": mgr, "has_node_modules": (root / "node_modules").is_dir(), "scripts": sorted(map(str, scripts))[:30],
            "installed": shutil.which(mgr) is not None}


def detect(root: Path) -> dict:
    root = Path(root)
    mgr, files = _py_manager(root)
    venv = find_venv(root)
    py = {"manager": mgr, "files": files, "venv": str(venv) if venv else None, "interpreter": interpreter(root),
          "needs_venv": mgr != "none" and venv is None}
    node = _node_info(root)
    sug: list[list[str]] = []
    if py["needs_venv"]:
        sug.append(["uv", "venv"] if mgr == "uv" and shutil.which("uv") else ["python3", "-m", "venv", ".venv"])
    if mgr == "uv":
        sug.append(["uv", "sync"])
    elif mgr == "poetry":
        sug.append(["poetry", "install"])
    elif mgr == "pip" and (root / "requirements.txt").is_file():
        sug.append([".venv/bin/pip" if os.name != "nt" else r".venv\Scripts\pip.exe", "install", "-r", "requirements.txt"])
    if node["manager"] != "none" and not node.get("has_node_modules"):
        sug.append([node["manager"], "install"])
    return {"python": py, "node": node, "suggested": sug}


def env_overlay(root: Path | None, base_path: str | None = None) -> dict[str, str]:
    """Variables para que un comando del proyecto use el venv y los binarios de node del PROPIO proyecto."""
    if not root:
        return {}
    root = Path(root)
    base_path = os.environ.get("PATH", "") if base_path is None else base_path
    extra: list[str] = []
    out: dict[str, str] = {}
    v = find_venv(root)
    if v:
        out["VIRTUAL_ENV"] = str(v)
        extra.append(str(_bin_dir(v)))
    nb = root / "node_modules" / ".bin"
    if nb.is_dir():
        extra.append(str(nb))
    if extra:
        out["PATH"] = os.pathsep.join([*extra, base_path]) if base_path else os.pathsep.join(extra)
    return out


def create_venv(root: Path) -> dict:
    """Crea `.venv` en la raíz del proyecto (sin instalar nada). Idempotente: si ya hay uno, lo devuelve."""
    from app.execution.commands import minimal_env
    root = Path(root)
    if not root.is_dir():
        raise ProjectEnvError("bad_root")
    if (v := find_venv(root)):
        return {"created": False, "venv": str(v), "interpreter": interpreter(root)}
    env = minimal_env()
    uv = shutil.which("uv") if (root / "uv.lock").is_file() else None
    py = shutil.which("python3") or shutil.which("python")
    if uv:
        argv = [uv, "venv", ".venv"]
    elif py:
        argv = [py, "-m", "venv", ".venv"]       # nunca sys.executable: empaquetada sería la propia app de Andromeda
    else:
        raise ProjectEnvError("no_python")
    try:
        cp = subprocess.run(argv, cwd=str(root), env=env, capture_output=True, timeout=_TIMEOUT_VENV, check=False,  # nosec B603
                            stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ProjectEnvError("venv_failed") from exc
    if cp.returncode != 0 or not find_venv(root):
        raise ProjectEnvError("venv_failed")
    return {"created": True, "venv": str(find_venv(root)), "interpreter": interpreter(root), "tool": Path(argv[0]).name}


__all__ = ["ProjectEnvError", "create_venv", "detect", "env_overlay", "find_venv", "interpreter"]
