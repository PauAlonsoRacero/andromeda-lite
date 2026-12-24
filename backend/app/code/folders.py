"""folders.py — carpetas de trabajo registradas para el modo «Andromeda Code» (1.4 §7).

El agente trabaja dentro de UNA carpeta que el usuario eligió y registró a propósito. Registrar una carpeta es la única forma de
darle al agente una raíz distinta del workspace por defecto: el trabajo no acepta rutas arbitrarias, solo el id de una carpeta ya registrada.
Se rechazan raíces peligrosas (raíz del disco, el home entero, directorios del sistema, carpetas de credenciales y la carpeta de datos).
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from pathlib import Path

MAX_FOLDERS = 20
_SYSTEM = ("/etc", "/usr", "/bin", "/sbin", "/lib", "/lib64", "/boot", "/sys", "/proc", "/dev", "/System", "/Library", "/Applications",
           "/private/etc", "/private/var/db", "/private/var/root", "/cores")   # macOS: /etc y /var son enlaces a /private
_WIN_SYSTEM = ("c:/windows", "c:/program files", "c:/program files (x86)", "c:/programdata")
from app.security.sensitive_paths import TOP_LEVEL_NAMES as _SECRET_PARTS      # SEC-04: lista única de rutas sensibles
_lock = threading.Lock()


class FolderError(ValueError):
    pass


class FolderMissing(FolderError):
    """La carpeta está registrada pero ya no existe en disco (borrada, desmontada o temporal limpiada por el sistema)."""


def _norm(p: Path) -> str:
    return str(p).replace("\\", "/").rstrip("/").lower() or "/"


def check_folder(path: str, data_dir: Path) -> Path:
    """Devuelve la ruta resuelta o lanza FolderError con el motivo."""
    raw = (path or "").strip()
    if not raw or "\0" in raw:
        raise FolderError("ruta vacía")
    p = Path(raw).expanduser()
    if not p.is_absolute():
        raise FolderError("indica una ruta absoluta")
    try:
        p = p.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise FolderMissing("la carpeta no existe") from exc
    if not p.is_dir():
        raise FolderError("no es una carpeta")
    n = _norm(p)
    home = Path.home().resolve()
    if p.parent == p or len(p.parts) <= 1:
        raise FolderError("no se puede usar la raíz del disco")
    if p == home or p in home.parents:
        raise FolderError("elige una carpeta de proyecto, no tu carpeta personal entera")
    if any(n == s.lower() or n.startswith(s.lower() + "/") for s in _SYSTEM) and home not in (p, *p.parents):
        raise FolderError("es una carpeta del sistema")
    if any(n == w or n.startswith(w + "/") for w in _WIN_SYSTEM):
        raise FolderError("es una carpeta del sistema")
    if _SECRET_PARTS & set(n.split("/")) or "/.config/gcloud" in n:
        raise FolderError("contiene credenciales")
    from app.security.sensitive_paths import is_sensitive as _is_sensitive          # AME-028: rutas sensibles multicomponente (llaveros, perfiles…)
    if _is_sensitive(p):
        raise FolderError("contiene credenciales")
    dd = Path(data_dir).resolve()
    if p == dd or dd in p.parents or p in dd.parents:
        raise FolderError("es la carpeta de datos de Andromeda")
    if not os.access(p, os.R_OK):
        raise FolderError("sin permiso de lectura")
    return p


def folder_id(p: Path) -> str:
    return hashlib.sha1(_norm(p).encode(), usedforsecurity=False).hexdigest()[:12]


_TEMP_PREFIXES = ("/private/var/folders/", "/var/folders/", "/tmp/", "/private/tmp/")  # nosec B108 — prefijos para RECONOCER carpetas temporales, no se crea nada ahí


def is_temp_folder(path: str, name: str = "") -> bool:
    """Carpeta temporal o de autopruebas (andromeda-selftest-*, pytest-*): no se ofrece como «reciente» en Code.
    Solo marca (campo `temp`), no la quita: el usuario puede seguir eligiéndola."""
    p = str(path or "").replace("\\", "/")
    n = name or p.rstrip("/").rsplit("/", 1)[-1]
    low = p.lower()
    return (p.startswith(_TEMP_PREFIXES) or "/appdata/local/temp/" in low
            or n.lower().startswith("andromeda-selftest") or n.startswith("pytest-"))


def is_selftest_entry(v: dict) -> bool:
    """Registro creado por la Prueba (selftest): carpeta temporal `andromeda-selftest-*` o su worktree `…-wt-zzselftest`."""
    p = str(v.get("path") or "").replace("\\", "/")
    n = str(v.get("name") or p.rstrip("/").rsplit("/", 1)[-1])
    return n.lower().startswith("andromeda-selftest") or "/andromeda-selftest-" in p.lower()


class FolderRegistry:
    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.path = self.data_dir / "code_folders.json"

    def _read(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, d: dict) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        from app.platform_support.fsutil import atomic_write_text as _awt  # CORE-04
        _awt(self.path, json.dumps(d, ensure_ascii=False, indent=2))

    def list(self) -> list[dict]:
        """Carpetas registradas. `missing`: ya no existe (se marca, no se borra: puede ser un disco desmontado).
        UI-B (migración): los registros huérfanos de la Prueba (`andromeda-selftest-*`) que ya no existen se purgan al listar."""
        out, d = [], self._read()
        huerfanos = [fid for fid, v in d.items() if is_selftest_entry(v) and not Path(v.get("path") or "/\0").is_dir()]
        if huerfanos:
            self.prune(only_missing=True)
            d = self._read()
        for fid, v in d.items():
            ok = Path(v["path"]).is_dir()
            out.append({"id": fid, "path": v["path"], "name": v.get("name", ""), "exists": ok, "missing": not ok, "parent": v.get("parent"), "thread": v.get("thread"),
                        "temp": is_temp_folder(v["path"], v.get("name", ""))})
        return sorted(out, key=lambda x: x["name"].lower())

    def prune(self, only_missing: bool = False) -> list[str]:
        """Quita los registros de la Prueba (y, con only_missing, solo los que ya no existen). Nunca toca carpetas del usuario."""
        with _lock:
            d = self._read()
            fuera = [fid for fid, v in d.items() if is_selftest_entry(v) and (not only_missing or not Path(v.get("path") or "/\0").is_dir())]
            if fuera:
                for fid in fuera:
                    del d[fid]
                self._write(d)
        return fuera

    def add(self, path: str, parent: str | None = None, thread: str | None = None) -> dict:
        """`thread`: carpeta aislada de un hilo. No cuenta para el tope: cada hilo abierto ya tiene el suyo."""
        p = check_folder(path, self.data_dir)
        with _lock:
            d = self._read()
            fid = folder_id(p)
            if fid not in d and not thread and sum(1 for v in d.values() if not v.get("thread")) >= MAX_FOLDERS:
                raise FolderError(f"máximo {MAX_FOLDERS} carpetas: quita alguna antes")
            d[fid] = {"path": str(p), "name": p.name, **({"parent": parent} if parent else {}), **({"thread": thread} if thread else {})}
            self._write(d)
        return {"id": fid, "path": str(p), "name": p.name, "exists": True, "parent": parent, "temp": is_temp_folder(str(p), p.name)}

    def remove(self, fid: str) -> bool:
        with _lock:
            d = self._read()
            if fid not in d:
                return False
            del d[fid]
            self._write(d)
            return True

    def parent_of(self, fid: str) -> str | None:
        return (self._read().get(fid) or {}).get("parent")

    def resolve(self, fid: str) -> Path:
        """Raíz de una carpeta registrada. Se vuelve a validar al usarla (pudo cambiar en disco)."""
        v = self._read().get(fid)
        if not v:
            raise FolderError("carpeta no registrada")
        return check_folder(v["path"], self.data_dir)
