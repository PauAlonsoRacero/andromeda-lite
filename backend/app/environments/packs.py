"""packs.py — complementos que se descargan solo si la persona lo pide (la app no los lleva dentro para no pesar).

Un `Pack` declara de dónde sale, cuánto ocupa, su licencia y la SHA-256 de cada archivo: sin suma conocida no hay descarga. Se baja a una
carpeta temporal, se comprueba y solo entonces se activa; un archivo cambiado se detecta al usarlo. Todo pasa por `guarded_sync_client`, así
que «Sin red» lo impide. Carpeta: `<datos>/runtimes/<grupo>/<id>/`."""
from __future__ import annotations

import hashlib
import json
import platform
import shutil
import stat
import sys
import tarfile
import tempfile
import threading
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from app.platform_support.fsutil import atomic_write_json

MAX_UNPACKED = 400 * 1024 ** 2


class PackError(ValueError):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code


@dataclass(frozen=True)
class File:
    name: str
    url: str
    sha256: str
    size: int
    unpack: bool = False                               # wheel, zip o tar.gz: se extrae
    into: str = ""                                     # subcarpeta donde se extrae


@dataclass(frozen=True)
class Pack:
    id: str
    group: str
    title: str
    license: str
    purpose: str
    files: Callable[[], tuple[File, ...]] = tuple       # según el sistema; vacío = no se puede descargar aquí
    manual: str = ""                                   # por qué no se descarga sola y qué puede hacer la persona
    needs: tuple[str, ...] = ()                        # módulos de Python que además hacen falta
    blocked: str = ""                                  # licencia incompatible: no se admite


def target() -> str:
    """darwin-arm64, linux-x86_64, win-amd64… para elegir el archivo."""
    m = platform.machine().lower()
    m = {"aarch64": "arm64", "amd64": "x86_64"}.get(m, m)
    return f"{'win' if sys.platform.startswith('win') else 'darwin' if sys.platform == 'darwin' else 'linux'}-{m}"


def _root() -> Path:
    from app.platform_support.paths import data_dir
    return data_dir() / "runtimes"


def folder(p: Pack, root: Path | None = None) -> Path:
    return (root or _root()) / p.group / p.id


def _missing(p: Pack) -> list[str]:
    from importlib.util import find_spec
    return [m for m in p.needs if find_spec(m) is None]


def status(p: Pack, root: Path | None = None) -> dict:
    files = () if p.blocked else p.files()
    d = folder(p, root)
    try:
        marca = json.loads((d / "pack.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        marca = None
    listo = bool(marca) and marca.get("sha256") == [f.sha256 for f in files] and all((d / f.name).is_file() and (d / f.name).stat().st_size == f.size for f in files if not f.unpack)
    faltan = _missing(p)
    state = "blocked" if p.blocked else "ready" if listo and not faltan else "needs_module" if listo else "available" if files else "manual"
    return {"id": p.id, "group": p.group, "title": p.title, "license": p.license, "purpose": p.purpose, "state": state, "size": sum(f.size for f in files),
            "missing": faltan, "note": p.blocked or p.manual, **({"job": dict(_jobs[p.id])} if p.id in _jobs else {})}


def path(p: Pack, name: str = "", root: Path | None = None) -> Path | None:
    """Ruta de un archivo del complemento listo para usar; None si no está o cambió (se vuelve a comprobar la suma una vez por proceso)."""
    if status(p, root)["state"] not in ("ready", "needs_module"):
        return None
    d = folder(p, root)
    for f in p.files():
        if not f.unpack and str(d / f.name) not in _checked:
            if _sha(d / f.name) != f.sha256:
                return None
            _checked.add(str(d / f.name))
    return d / name if name else d


_checked: set[str] = set()
_jobs: dict[str, dict] = {}
_lock = threading.Lock()


def _sha(f: Path) -> str:
    with f.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def _extract(src: Path, dest: Path) -> None:
    """Extrae comprobando ANTES tamaño y rutas: nada fuera de `dest`, ni enlaces, ni dispositivos."""
    if tarfile.is_tarfile(src):
        with tarfile.open(src) as t:
            miembros = [(m, m.name, m.size) for m in t.getmembers() if not m.isdir()]
            if any(not m.isfile() for m, _, _ in miembros):
                raise PackError("bad_archive", "ruta no válida dentro del complemento")
            _write(miembros, dest, t.extractfile)
        return
    with zipfile.ZipFile(src) as z:
        infos = [i for i in z.infolist() if not i.is_dir()]
        if any(stat.S_ISLNK(i.external_attr >> 16) for i in infos):
            raise PackError("bad_archive", "ruta no válida dentro del complemento")
        _write([(i, i.filename, i.file_size) for i in infos], dest, z.open)


def _write(entries: list, dest: Path, opener) -> None:
    if len(entries) > 20_000 or sum(n for _, _, n in entries) > MAX_UNPACKED:
        raise PackError("too_big", "el complemento descomprimido es demasiado grande")
    if any(Path(n).is_absolute() or ".." in Path(n).parts or "\\" in n or ":" in n for _, n, _ in entries):
        raise PackError("bad_archive", "ruta no válida dentro del complemento")
    for e, name, _ in entries:
        out = dest / name
        out.parent.mkdir(parents=True, exist_ok=True)
        with opener(e) as a, out.open("xb") as b:
            shutil.copyfileobj(a, b, 1 << 16)


def install(p: Pack, root: Path | None = None, *, client=None) -> Path:
    """Descarga, comprueba y activa. Es la acción de una persona (botón o CLI): ningún motor la llama por su cuenta."""
    if p.blocked:
        raise PackError("blocked", p.blocked)
    files = p.files()
    if not files:
        raise PackError("manual", p.manual or f"no hay paquete para {target()}")
    from app.security.netpolicy import guarded_sync_client
    dest = folder(p, root)
    dest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    job = _jobs[p.id] = {"state": "downloading", "done": 0, "total": sum(f.size for f in files), "error": ""}
    try:
        with tempfile.TemporaryDirectory(prefix=".pack-", dir=dest.parent) as t:
            tmp = Path(t) / "pack"
            tmp.mkdir()
            own = client is None
            c = client or guarded_sync_client("runtime_pack", trust_env=True, follow_redirects=True, timeout=60)
            try:
                for f in files:
                    h, n = hashlib.sha256(), 0
                    with c.stream("GET", f.url) as r:
                        r.raise_for_status()
                        with (tmp / f.name).open("wb") as fh:
                            for chunk in r.iter_bytes(1 << 18):
                                n += len(chunk)
                                if n > f.size:
                                    raise PackError("size", f"{f.name}: más grande de lo declarado")
                                h.update(chunk)
                                fh.write(chunk)
                                job["done"] += len(chunk)
                    if n != f.size or h.hexdigest() != f.sha256:
                        raise PackError("checksum", f"{f.name}: la suma SHA-256 no coincide; no se instala")
            finally:
                if own:
                    c.close()
            job["state"] = "verifying"
            for f in files:
                if f.unpack:
                    _extract(tmp / f.name, tmp / f.into)
                    (tmp / f.name).unlink()
            atomic_write_json(tmp / "pack.json", {"id": p.id, "sha256": [f.sha256 for f in files], "license": p.license})
            with _lock:
                if dest.exists():
                    shutil.rmtree(dest)
                tmp.rename(dest)
        job["state"] = "ready"
        return dest
    except Exception as exc:
        job |= {"state": "error", "error": str(exc)[:200]}
        raise


def start(p: Pack) -> bool:
    """Instala en segundo plano. False si ya está en marcha."""
    with _lock:
        if _jobs.get(p.id, {}).get("state") in ("downloading", "verifying"):
            return False
        _jobs[p.id] = {"state": "downloading", "done": 0, "total": 0, "error": ""}

    def run():
        import contextlib
        with contextlib.suppress(Exception):            # el error ya queda en el trabajo
            install(p)
    threading.Thread(target=run, name=f"pack-{p.id}", daemon=True).start()
    return True


def remove(p: Pack, root: Path | None = None) -> bool:
    d = folder(p, root)
    if not d.is_dir():
        return False
    shutil.rmtree(d)
    _jobs.pop(p.id, None)
    return True


# ── Typst: compilador de PDF editorial (≈ 30 MB, Apache-2.0) ──
_TYPST_V = "0.15.2"
_TYPST = {
    "darwin-arm64": ("34/22/36e0a357dd4cd984edd5c5dfa99cf01753a59839012b3e20edddae8e95b4", "macosx_11_0_arm64", 30359009, "19d77c2eb4c423f2517f585ce7876bd4fc96d9c2355985c7b1e0943c1b3c4541"),
    "darwin-x86_64": ("ee/f9/fd7670f5a802ea314a11479be32409cae473230a5fce5ad54b5141bb4cc8", "macosx_10_12_x86_64", 30805242, "d6d8a9c7700202fdd8488ffbcbe959d3f730590905bfbbfdcbb781e1c403e923"),
    "linux-x86_64": ("0a/e1/699c7ed6c3719c7c302ba4fcd164cfadbbff8eccd0708830dc115f12dd7b", "manylinux2014_x86_64.manylinux_2_17_x86_64", 34108350, "99fe0916980cab453e60332125e133c737bf3b76efd325b60d055c551e5887a1"),
    "linux-arm64": ("5a/65/c609ad773e9ea4bf0183fd3f39d7a7b81f86f56206a8578bcb673d145d79", "manylinux2014_aarch64.manylinux_2_17_aarch64", 35458649, "11c6f06b47dd0e3448720d120ab79dd488b83a5c525f66133f8ebc6f909404b1"),
    "win-x86_64": ("58/69/c30e8d8fdad3532f730a71f6f251028050f4c09d042da2d52123b73e21f8", "win_amd64", 29629447, "98b69d80bf15ce36528b89e68a83a5af130071865f0bf96e24c118fa114592ec"),
}


def _typst_files() -> tuple[File, ...]:
    row = _TYPST.get(target())
    if row is None:
        return ()
    ruta, plat, size, sha = row
    name = f"typst-{_TYPST_V}-cp39-abi3-{plat}.whl"
    return (File(name, f"https://files.pythonhosted.org/packages/{ruta}/{name}", sha, size, unpack=True),)


TYPST = Pack("typst", "docs", "Typst", "Apache-2.0", "PDF editorial (portada, índice, notas) y presentaciones técnicas", _typst_files)

# Touying y Fletcher con todo lo que importan (comprobado el 22-dic-2026): Typst los lee de aquí y nunca los pide a la red.
_TYPST_PKGS = (
    ("touying", "0.8.1", 273065, "fdd38f88b190a88ff42c9908dcf25c8085c9f206ecd2753f85215596e80b9e92"),
    ("fletcher", "0.6.0", 63202, "c6e2718bc14ad6d759f560ec75c99ea76466ac24cf213f6fdfabb56b96c8fe48"),
    ("cetz", "0.5.3", 249144, "79ca64869c60aefaf0eccc7e7371ab47cc6cb85bce1ad222e42cf1879c965b5f"),
    ("oxifmt", "1.0.0", 20124, "7d17a1fc8ad01740ec3cb2b03c7360a4225ff9318e5710765fa98ea6fd59594f"),
    ("meander", "0.4.6", 27184, "36e0628fa9fd79d4b063949a40ad326e3215c9e64dab7c839daf7b6a52e04b67"),
    ("hy-dro-gen", "0.1.1", 871308, "6b5790008609ca6e32518a26bf5b9b0a4cd7f1556b3e3e067e7fff73fb9b0b14"),
    ("uniwarn", "0.1.1", 3706, "68247432dab1b165c16055411c0f0ec154a63d7fcf5ef0f65906269695d368ea"),
)


def _package_files() -> tuple[File, ...]:
    return tuple(File(f"{n}-{v}.tar.gz", f"https://packages.typst.org/preview/{n}-{v}.tar.gz", sha, size, unpack=True, into=f"preview/{n}/{v}") for n, v, size, sha in _TYPST_PKGS)


TYPST_PACKAGES = Pack("typst-slides", "docs", "Touying, CeTZ y Fletcher", "MIT · LGPL-3.0 (CeTZ)", "Presentaciones técnicas con pasos, ecuaciones y diagramas", _package_files)
