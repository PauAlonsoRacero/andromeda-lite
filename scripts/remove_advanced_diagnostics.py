#!/usr/bin/env python3
"""Quita «Diagnóstico avanzado» (Andromeda Developer dentro de Lite) antes de aprobar la versión final de la 1.2.

Borra las dos carpetas de la función, su test, este mismo script y su lanzador, deshace el único cambio en línea (App.jsx) y elimina
todas las líneas marcadas con la marca de la función. Después Lite queda como sin ella. Uso (desde la raíz del proyecto):
    python3 scripts/remove_advanced_diagnostics.py            (o: bash scripts/remove_advanced_diagnostics.sh)
    python3 scripts/remove_advanced_diagnostics.py --check    (solo dice qué haría; no cambia nada)
"""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MARK = "ADV" + "-DIAG"
DIRS = ["backend/app/advanced_diag", "frontend/src/components/advanced-diagnostics"]
FILES = ["tests/test_advanced_diag.py", "tests/test_advanced_diag_multistep_15dic.py", "scripts/remove_advanced_diagnostics.sh", "scripts/remove_advanced_diagnostics.py"]
INLINE = {
    "backend/app/__init__.py": [
        ("    if _diagnostics_available():\n        try:", "        try:"),
    ],
    "frontend/src/App.jsx": [
        ("<AdvDiagTabs><DiagnosticsPanel /></AdvDiagTabs>{/* " + MARK + " */}", "<DiagnosticsPanel />"),
        ("<AdvDiagTabs><DiagnosticsPanel /></AdvDiagTabs></DiagnosticGate>{/* " + MARK + " */}",
         "<DiagnosticsPanel /></DiagnosticGate>"),
    ],
}
SCAN = ["backend", "frontend/src", "desktop.py", "build_desktop.spec", "tests", "cli", "scripts"]
EXT = {".py", ".js", ".jsx", ".ts", ".tsx", ".spec", ".css", ".html"}
SKIP = {"node_modules", "dist", "__pycache__", ".git"}


def files():
    for s in SCAN:
        p = ROOT / s
        if p.is_file():
            yield p
        elif p.is_dir():
            for f in p.rglob("*"):
                if f.is_file() and f.suffix in EXT and not (set(f.relative_to(ROOT).parts) & SKIP):
                    yield f


def main(argv):
    check = "--check" in argv
    acts = []
    for rel, reps in INLINE.items():
        p = ROOT / rel
        if p.exists():
            t = p.read_text("utf-8")
            for a, b in reps:
                if a in t:
                    acts.append(f"deshacer el cambio en línea de {rel}")
                    t = t.replace(a, b)
            if not check:
                p.write_text(t, "utf-8")
    own = {(ROOT / f).resolve() for f in FILES}
    for f in files():
        if f.resolve() in own or any((ROOT / d) in f.parents for d in DIRS):
            continue
        t = f.read_text("utf-8", errors="replace")
        if MARK not in t:
            continue
        keep = [ln for ln in t.splitlines(keepends=True) if MARK not in ln]
        acts.append(f"quitar {len(t.splitlines()) - len(keep)} líneas de {f.relative_to(ROOT)}")
        if not check:
            f.write_text("".join(keep), "utf-8")
    for d in DIRS:
        if (ROOT / d).exists():
            acts.append(f"borrar {d}/")
            if not check:
                shutil.rmtree(ROOT / d)
    for f in FILES:
        if (ROOT / f).exists():
            acts.append(f"borrar {f}")
            if not check:
                (ROOT / f).unlink()
    print("\n".join(acts) if acts else "Nada que quitar: «Diagnóstico avanzado» ya no está.")
    if not check and acts:
        print("\nListo. Recompila la interfaz (cd frontend && npm run build). Los datos de <carpeta de datos>/advanced_diag/ puedes borrarlos a mano.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
