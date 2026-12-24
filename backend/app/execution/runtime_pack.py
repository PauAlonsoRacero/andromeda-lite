"""Instala y descubre el complemento local del bundle ligero de macOS."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import platform
import shutil
import stat
import sys
import tempfile
import zipfile


def _manifest(root: Path) -> dict | None:
    try:
        manifest = json.loads((root / "packaging" / "macos-extras.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    if manifest["architecture"] != platform.machine() or manifest["python"] != list(sys.version_info[:2]):
        raise ValueError("el complemento no corresponde a esta arquitectura o versión de Python")
    return manifest


def directory(root: Path, data: Path) -> Path | None:
    manifest = _manifest(root)
    if manifest is None:
        return None
    installed = data / "runtimes" / ("macos-" + manifest["sha256"])
    return installed if installed.is_dir() else None


def activate(root: Path, data: Path) -> Path | None:
    installed = directory(root, data)
    if installed is not None:
        sys.path.append(str(installed / "site-packages"))
    return installed


def install(root: Path, data: Path, pack: Path) -> Path:
    manifest = _manifest(root)
    if manifest is None:
        raise ValueError("esta compilación no admite el complemento ligero")
    parent = data / "runtimes"
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = parent / ("macos-" + manifest["sha256"])
    with pack.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != manifest["sha256"]:
            raise ValueError("la suma SHA-256 del complemento no coincide con la del bundle")
        stream.seek(0)
        if target.is_dir():
            return target
        with tempfile.TemporaryDirectory(prefix=".install-", dir=parent) as temporary:
            stage = Path(temporary) / "pack"
            stage.mkdir(mode=0o700)
            with zipfile.ZipFile(stream) as archive:
                files = archive.infolist()
                if len(files) > 40_000 or sum(item.file_size for item in files) > 700 * 1024**2:
                    raise ValueError("complemento demasiado grande")
                for item in files:
                    name = Path(item.filename)
                    if (not name.parts or name.parts[0] not in ("site-packages", "claude")
                            or ".." in name.parts or "\\" in item.filename or stat.S_ISLNK(item.external_attr >> 16)):
                        raise ValueError("ruta no válida en el complemento")
                    out = stage / name
                    out.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(item) as source, out.open("xb") as dest:
                        shutil.copyfileobj(source, dest, length=64 * 1024)
                    if item.external_attr >> 16 & 0o111:
                        out.chmod(0o700)
            try:
                stage.rename(target)
            except OSError:
                if not target.is_dir():
                    raise
    return target
