"""Sondeo del volumen (sensibilidad a mayúsculas y a normalización Unicode), memorizado por `st_dev` (N42-007, PERF-ARCH).
Sale de `version_store` para no crecer su presupuesto de líneas."""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from app.platform_support import paths as _paths

_PROBE_CACHE: dict[int, tuple[bool, bool]] = {}


def _probe_volume(root: Path) -> tuple[bool, bool]:
    """(insensible a mayúsculas, insensible a normalización Unicode) del volumen de `root`. PERF-ARCH: el resultado depende del
    VOLUMEN, no de la carpeta, así que se memoriza por `st_dev` (antes cada `VersionStore` creaba y borraba un archivo de sonda en la
    raíz del proyecto: escritura de disco por almacén abierto y, si el borrado fallaba, basura `.andromeda-probe-*`)."""
    try:
        dev = os.stat(root).st_dev
    except OSError:
        return _probe_volume_uncached(root)
    r = _PROBE_CACHE.get(dev)
    if r is None:
        r = _PROBE_CACHE[dev] = _probe_volume_uncached(root)
    return r


def _probe_dir(root: Path) -> Path:
    """Carpeta donde sondear: la carpeta de DATOS de la app si está en el mismo volumen que `root` (así nunca se escribe en la raíz del
    proyecto del usuario ni en la del repo); si es otro volumen, el sondeo ha de hacerse en `root` (lo que mide es ese volumen)."""
    try:
        datos = _paths.data_dir()
        datos.mkdir(parents=True, exist_ok=True)
        if os.stat(datos).st_dev == os.stat(root).st_dev:
            return datos
    except OSError:
        pass
    return Path(root)


def _probe_volume_uncached(root: Path) -> tuple[bool, bool]:
    """Sondeo real (N42-007) con archivos temporales, dentro de una subcarpeta temporal que se borra siempre (try/finally).
    Si no se puede sondear, el comportamiento anterior (ambos True)."""
    tmp: Path | None = None
    try:
        tmp = Path(tempfile.mkdtemp(prefix=".andromeda-probe-", dir=_probe_dir(root)))
        base = "p"
        (tmp / (base + "-aé")).write_bytes(b"")                           # «é» precompuesta (NFC)
        caso = os.path.lexists(tmp / (base + "-AÉ"))
        norm = os.path.lexists(tmp / (base + "-a" + "e\u0301"))
        return bool(caso), bool(norm)
    except OSError:
        return True, True
    finally:
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)
