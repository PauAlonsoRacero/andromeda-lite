"""cli_session.py — archivo de sesión para el CLI (C36).

El servidor genera un token por arranque (F21). El CLI, que corre en otro
proceso del mismo usuario, lo lee de `session.json` en el directorio de datos,
creado con permisos 0600 (solo el usuario). Así no hace falta copiar el token a
mano ni dejarlo en variables de entorno compartidas.
"""
from __future__ import annotations

from app.platform_support import paths as _paths
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

SESSION_FILE = "session.json"
RUNTIME_FILE = "runtime.json"
API_VERSION = 1                     # versión de la API de control que hablan CLI, extensión y servidor MCP


def data_dir() -> Path:
    return _paths.data_dir()


def write_session_file(token: str, port: int, *, data_dir: Path | None = None) -> Path:
    destino_dir = Path(data_dir) if data_dir else globals()["data_dir"]()
    destino_dir.mkdir(parents=True, exist_ok=True)
    ruta = destino_dir / SESSION_FILE
    tmp = destino_dir / (SESSION_FILE + ".tmp")
    cuerpo = json.dumps({"url": f"http://127.0.0.1:{int(port)}", "token": token,
                         "pid": os.getpid()})
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(cuerpo)
    try:
        os.chmod(tmp, 0o600)          # por si el archivo ya existía con otros permisos
    except OSError:
        pass
    os.replace(tmp, ruta)
    return ruta


def remove_session_file() -> None:
    try:
        (data_dir() / SESSION_FILE).unlink()
    except OSError:
        pass


# ── runtime.json (1.3, F69): descubrimiento de la app por CLI, extensión de VS Code y servidor MCP ──────────────────
def pid_alive(pid) -> bool:
    """¿Vive ese proceso? Sin dependencias: señal 0 en POSIX, OpenProcess en Windows."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if sys.platform == "win32":
        try:
            import ctypes
            k32 = ctypes.windll.kernel32
            h = k32.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return False
            code = ctypes.c_ulong()
            ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
            k32.CloseHandle(h)
            return bool(ok) and code.value == 259            # STILL_ACTIVE
        except Exception:                                   # noqa: BLE001
            return True                                     # sin certeza: no descartar un backend que quizá vive
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True                                         # existe, es de otro usuario
    except OSError:
        return False
    return True


def _write_private(destino: Path, cuerpo: str) -> Path:
    tmp = destino.with_name(destino.name + ".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(cuerpo)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, destino)
    return destino


def write_runtime_file(token: str, port: int, *, version: str = "", instance_id: str = "", mode: str = "desktop",
                       data_dir: Path | None = None) -> Path:
    """Escribe `runtime.json` (0600) con lo que un cliente necesita para encontrar y autenticarse con este backend.
    También deja `session.json` (formato anterior) para que un CLI viejo siga funcionando."""
    destino_dir = Path(data_dir) if data_dir else globals()["data_dir"]()
    destino_dir.mkdir(parents=True, exist_ok=True)
    cuerpo = {"version": version, "api_version": API_VERSION, "port": int(port), "url": f"http://127.0.0.1:{int(port)}",
              "pid": os.getpid(), "instance_id": instance_id, "token": token, "mode": mode,
              "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    write_session_file(token, port, data_dir=destino_dir)
    return _write_private(destino_dir / RUNTIME_FILE, json.dumps(cuerpo))


def read_runtime(data_dir: Path | None = None, *, require_alive: bool = True) -> dict | None:
    """`runtime.json` del backend que corre; None si no existe, está corrupto o su proceso ya no vive."""
    base = Path(data_dir) if data_dir else globals()["data_dir"]()
    try:
        info = json.loads((base / RUNTIME_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(info, dict) or not info.get("port"):
        return None
    if require_alive and not pid_alive(info.get("pid")):
        return None
    return info


def backend_owner(data_dir: Path | None = None) -> dict | None:
    """Otro backend vivo sobre estos mismos datos (un solo dueño del SQLite). None si el dueño soy yo o no hay."""
    info = read_runtime(data_dir)
    return info if info and info.get("pid") != os.getpid() else None


def remove_runtime_files(data_dir: Path | None = None) -> None:
    """Al apagar: quita runtime.json y session.json, pero solo si son de este proceso (no pisar a otro backend)."""
    base = Path(data_dir) if data_dir else globals()["data_dir"]()
    for nombre in (RUNTIME_FILE, SESSION_FILE):
        ruta = base / nombre
        try:
            if json.loads(ruta.read_text(encoding="utf-8")).get("pid") == os.getpid():
                ruta.unlink()
        except (OSError, ValueError):
            pass
