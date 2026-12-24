"""core/install_env.py — AD4 GP-02: para QUÉ entorno se instala (Windows nativo, WSL, macOS, Linux) y sin mezclar rutas. Función PURA.

`install_env()` detecta el entorno por señales del sistema inyectables (plataforma, variables, texto de /proc/version) y devuelve los
directorios de datos/configuración PROPIOS de ese entorno (`paths.platform_data_dir`; en WSL, los de Linux dentro de la distro, nunca
`/mnt/c/...` ni `\\\\wsl$`). `plan_env()` da el `env` que acepta `install_tx.plan` (`scope_root` = la raíz del entorno) y `check_paths()` rechaza
rutas del OTRO lado (Windows desde WSL y viceversa). `describe()` es la línea que el plan muestra: «Se instala para: …».
Lo que NO se prueba aquí: Windows y WSL reales (BLOQUEADO: se simulan las señales)."""
from __future__ import annotations

import re
from pathlib import Path, PurePosixPath, PureWindowsPath

from app.platform_support import paths

ENVS = ("windows", "wsl", "macos", "linux")
LABELS = {"windows": "Windows nativo", "wsl": "WSL (Linux dentro de Windows)", "macos": "macOS", "linux": "Linux"}
_WIN_DRIVE = re.compile(r"^[A-Za-z]:[\\/]")
_WSL_MNT = re.compile(r"^/mnt/[a-z]/", re.I)
_UNC_WSL = re.compile(r"^[\\/]{2}(wsl\$|wsl\.localhost)[\\/]", re.I)


def detect_env(*, platform: str | None = None, environ: dict | None = None, proc_version: str | None = None) -> tuple[str, list[str]]:
    """(entorno, señales). WSL = Linux con WSL_DISTRO_NAME/WSL_INTEROP o «microsoft» en /proc/version."""
    import os
    import sys
    platform = platform if platform is not None else sys.platform
    env = environ if environ is not None else os.environ
    if platform == "win32":
        return "windows", ["sys.platform=win32"]
    if platform == "darwin":
        return "macos", ["sys.platform=darwin"]
    señales = []
    if env.get("WSL_DISTRO_NAME"):
        señales.append(f"WSL_DISTRO_NAME={env['WSL_DISTRO_NAME']}")
    if env.get("WSL_INTEROP"):
        señales.append("WSL_INTEROP")
    if proc_version is None:
        try:
            proc_version = Path("/proc/version").read_text(encoding="utf-8", errors="replace")[:400]
        except OSError:
            proc_version = ""
    if "microsoft" in (proc_version or "").lower():
        señales.append("/proc/version menciona microsoft")
    return ("wsl", señales) if señales else ("linux", [f"sys.platform={platform}"])


def install_env(*, platform: str | None = None, environ: dict | None = None, proc_version: str | None = None,
                home: Path | str | None = None) -> dict:
    name, señales = detect_env(platform=platform, environ=environ, proc_version=proc_version)
    env = environ if environ is not None else __import__("os").environ
    posix = name != "windows"
    h = Path(home) if home is not None else None
    base_plat = "win32" if name == "windows" else "darwin" if name == "macos" else "linux"
    data = paths.platform_data_dir(home=h, platform=base_plat, environ=dict(env))
    distro = env.get("WSL_DISTRO_NAME") if name == "wsl" else None
    return {"env": name, "label": LABELS[name] + (f" · {distro}" if distro else ""), "signals": señales, "distro": distro,
            "path_style": "posix" if posix else "windows", "data_dir": str(data), "config_dir": str(data),
            "foreign": ["windows"] if name == "wsl" else ["posix", "wsl"] if name == "windows" else ["windows"],
            "home": str(h) if h else None}


def check_path(info: dict, p: str) -> tuple[bool, str]:
    """¿Esta ruta pertenece al entorno de destino? Rechaza la del otro lado en vez de normalizarla en silencio."""
    p = str(p)
    if info["env"] == "wsl" or info["env"] in ("linux", "macos"):
        if _WIN_DRIVE.match(p) or _UNC_WSL.match(p) or "\\" in p:
            return False, "ruta de Windows: no se mezcla con un entorno " + info["env"]
        if info["env"] == "wsl" and _WSL_MNT.match(p):
            return False, "ruta de Windows montada (/mnt/<unidad>) desde WSL: la configuración de Windows no se toca"
        return (True, "") if p.startswith("/") or not PurePosixPath(p).is_absolute() else (False, "ruta no válida")
    # Windows nativo
    if _UNC_WSL.match(p):
        return False, "ruta de una distro WSL desde Windows: la configuración de WSL no se toca"
    if p.startswith("/") and not p.startswith("//"):
        return False, "ruta POSIX en Windows nativo: no se mezcla"
    return (True, "") if PureWindowsPath(p).is_absolute() or not _WIN_DRIVE.match(p) else (False, "ruta no válida")


def check_plan_paths(info: dict, plan: dict) -> list[str]:
    """Motivos por los que un plan de `install_tx` toca rutas de otro entorno (lista vacía = coherente)."""
    malos = []
    r_ok, r_why = check_path(info, plan.get("root", ""))
    if not r_ok:
        malos.append(f"raíz {plan.get('root')}: {r_why}")
    for c in plan.get("components", []):
        for f in c.get("files", []):
            ok, why = check_path(info, f.get("path", ""))
            if not ok:
                malos.append(f"{c.get('id')}:{f.get('path')}: {why}")
    return malos


def plan_env(info: dict | None = None, **kw) -> dict:
    """`env` para `install_tx.plan`: la raíz de usuario es la del ENTORNO detectado, no la de otro."""
    info = info or install_env(**kw)
    return {"scope_root": info["data_dir"], "install_env": info["env"], "requested_by": "human"}


def describe(info: dict) -> str:
    return f"Se instala para: {info['label']} · datos y configuración en {info['data_dir']} (no se toca la configuración del otro lado)"


def annotate_plan(plan: dict, info: dict) -> dict:
    """Añade al plan el entorno de destino y las incoherencias de rutas. No modifica el plan recibido."""
    return {**plan, "install_env": {"env": info["env"], "label": info["label"], "data_dir": info["data_dir"], "signals": info["signals"],
                                      "path_mismatches": check_plan_paths(info, plan), "text": describe(info)}}
