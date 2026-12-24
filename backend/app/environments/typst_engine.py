"""typst_engine.py — compila Typst sin red. El compilador es un complemento (≈ 30 MB): si no está, quien llama usa reportlab.

El texto de la persona nunca se escribe como código: `lit` lo mete en una cadena de Typst, así que ni `#import` ni un corchete suelto hacen nada.
Solo se leen los archivos que se pasan en `files`, dentro de una carpeta temporal, y los paquetes que ya estén en el complemento."""
from __future__ import annotations

import importlib
import re
import sys
import tempfile
from pathlib import Path

from app.environments import packs

_IMPORT = re.compile(r'"@([a-z]+)/([a-z0-9-]+):([0-9.]+)"')


class TypstError(ValueError):
    pass


def _module():
    try:
        return importlib.import_module("typst")
    except ImportError:
        d = packs.path(packs.TYPST)
        if d is None:
            return None
        sys.path.append(str(d))                                        # al final: nunca tapa un módulo de la app
        try:
            return importlib.import_module("typst")
        except ImportError:
            return None


def available() -> bool:
    return _module() is not None


def packages_dir() -> Path:
    """Paquetes de Typst (Touying, CeTZ, Fletcher): otro complemento, con la forma `preview/<nombre>/<versión>/`."""
    return packs.folder(packs.TYPST_PACKAGES)


def has_packages(*specs: str) -> bool:
    return packs.path(packs.TYPST_PACKAGES) is not None and all((packages_dir() / "preview" / s.replace(":", "/") / "typst.toml").is_file() for s in specs)


def lit(text) -> str:
    """Texto → cadena de Typst. Los caracteres de control desaparecen."""
    t = "".join(c for c in str("" if text is None else text) if c in "\n\t" or ord(c) >= 32)
    return '"' + t.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t") + '"'


def fonts_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "artifacts" / "fonts"


def compile(source: str, files: dict[str, bytes] | None = None, *, fmt: str = "pdf", ppi: float = 144):       # noqa: A001 — es lo que hace
    """PDF (bytes) o, con `fmt="png"`, una lista de PNG. Errores de Typst → `TypstError` con su mensaje."""
    typst = _module()
    if typst is None:
        raise TypstError("Typst no está instalado")
    for ns, name, ver in _IMPORT.findall(source):
        if ns != "preview" or not has_packages(f"{name}:{ver}"):
            raise TypstError(f"falta el paquete de Typst {name} {ver}")    # sin esto el compilador intentaría descargarlo
    with tempfile.TemporaryDirectory(prefix="andromeda-typst-") as d:
        raiz = Path(d).resolve()
        for n, b in (files or {}).items():
            f = raiz / n
            if not f.resolve().is_relative_to(raiz):
                raise TypstError("ruta de archivo no válida")
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b)
        (raiz / "main.typ").write_text(source, encoding="utf-8")
        try:
            r = typst.compile(str(raiz / "main.typ"), root=str(raiz), font_paths=[str(fonts_dir())], format=fmt, package_path=str(packages_dir()), package_cache_path=str(raiz / "nada"),
                              **({"ppi": ppi} if fmt == "png" else {}))
        except Exception as exc:                                       # noqa: BLE001 — el módulo lanza su propia excepción
            raise TypstError(str(exc)[:600]) from exc
    return r if fmt == "pdf" else (r if isinstance(r, list) else [r])
