#!/usr/bin/env python3
"""check_size.py — carraca de tamaño de archivos (DBG-052 mecanismo, DBG-054 tope por hoja, DBG-058 función de arranque).

Reglas (docs/dev/size-baseline.json = {ruta: bytes}):
  1. Archivo en la línea base → falla si pesa MÁS que su valor. Solo puede bajar.
  2. Archivo fuera de la línea base → falla si supera 30 KB (py/jsx/js) o 60 KB (css).
  3. `--update` solo BAJA valores (y quita los que ya caben bajo el tope); nunca los sube ni añade archivos nuevos.
  4. `--init` crea la línea base la primera vez (con lo que hoy supera el tope); se niega si ya existe.
  5. `--startup` AVISA (exit 0) de funciones de más de 80 líneas en desktop.py y backend/app/__init__.py (DBG-058).
Alcance: backend/app/**/*.py, frontend/src/**/*.{jsx,js,css}, desktop.py, cli/**/*.py. Se excluyen i18n/, generados y locks.
Uso: python scripts/check_size.py [--root DIR] [--init | --update | --startup]
"""
from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

LIM_CODE, LIM_CSS = 30 * 1024, 60 * 1024
BASELINE = "docs/dev/size-baseline.json"
STARTUP_FILES = ("desktop.py", "backend/app/__init__.py")
STARTUP_MAX_LINES = 80
_EXCL = ("node_modules", "__pycache__", "/i18n/", "/dist/", "/build/", "/locks/")


def limite(ruta: str) -> int:
    return LIM_CSS if ruta.endswith(".css") else LIM_CODE


def archivos(root: Path) -> dict[str, int]:
    pats = [("backend/app", "*.py"), ("frontend/src", "*.jsx"), ("frontend/src", "*.js"), ("frontend/src", "*.css"), ("cli", "*.py")]
    out: dict[str, int] = {}
    for base, pat in pats:
        for f in (root / base).rglob(pat) if (root / base).is_dir() else ():
            rel = f.relative_to(root).as_posix()
            if f.is_file() and not any(x in "/" + rel for x in _EXCL):
                out[rel] = f.stat().st_size
    if (root / "desktop.py").is_file():
        out["desktop.py"] = (root / "desktop.py").stat().st_size
    return out


def cargar(root: Path) -> dict[str, int] | None:
    f = root / BASELINE
    return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else None


def comprobar(root: Path) -> list[str]:
    base, hoy = cargar(root), archivos(root)
    if base is None:
        return [f"falta {BASELINE}: créala una vez con --init"]
    fallos = []
    for ruta, n in sorted(hoy.items()):
        if ruta in base:
            if n > base[ruta]:
                fallos.append(f"{ruta}: {n} B > línea base {base[ruta]} B (extrae lo que añadiste a un módulo nuevo)")
        elif n > limite(ruta):
            fallos.append(f"{ruta}: {n} B supera el tope de {limite(ruta)} B para archivos nuevos")
    return fallos


def inicializar(root: Path) -> dict[str, int]:
    f = root / BASELINE
    if f.exists():
        raise SystemExit(f"{BASELINE} ya existe: usa --update (solo baja valores)")
    base = {r: n for r, n in sorted(archivos(root).items()) if n > limite(r)}
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(base, indent=1, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    return base


def actualizar(root: Path) -> dict[str, int]:
    base, hoy = cargar(root), archivos(root)
    if base is None:
        raise SystemExit(f"falta {BASELINE}: --init primero")
    nuevo = {}
    for ruta, v in base.items():
        n = hoy.get(ruta)
        if n is None or n <= limite(ruta):
            continue                                           # borrado o ya bajo el tope: sale de la línea base
        nuevo[ruta] = min(v, n)                                # nunca sube
    (root / BASELINE).write_text(json.dumps(nuevo, indent=1, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    return nuevo


def funciones_largas(root: Path, max_lineas: int = STARTUP_MAX_LINES) -> list[str]:
    avisos = []
    for rel in STARTUP_FILES:
        f = root / rel
        if not f.is_file():
            continue
        try:
            arbol = ast.parse(f.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for nodo in ast.walk(arbol):
            if isinstance(nodo, (ast.FunctionDef, ast.AsyncFunctionDef)) and (nodo.end_lineno - nodo.lineno + 1) > max_lineas:
                avisos.append(f"{rel}:{nodo.lineno} {nodo.name}() tiene {nodo.end_lineno - nodo.lineno + 1} líneas (> {max_lineas})")
    return avisos


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--init", action="store_true")
    g.add_argument("--update", action="store_true")
    g.add_argument("--startup", action="store_true")
    a = ap.parse_args(argv)
    if a.init:
        print(f"línea base creada: {len(inicializar(a.root))} archivos")
        return 0
    if a.update:
        print(f"línea base actualizada (solo a la baja): {len(actualizar(a.root))} archivos")
        return 0
    if a.startup:
        for av in funciones_largas(a.root):
            print("AVISO", av)
        return 0                                               # modo aviso: no falla
    fallos = comprobar(a.root)
    for f in fallos:
        print("FALLO", f, file=sys.stderr)
    return 1 if fallos else 0


if __name__ == "__main__":
    sys.exit(main())
