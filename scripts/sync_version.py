#!/usr/bin/env python3
"""
sync_version.py — Propaga la versión de VERSION a frontend y backend.

Fuente única de verdad: el archivo VERSION en la raíz. Ejecuta esto tras
cambiar la versión (o en CI al crear un tag) para que frontend/version.js,
backend/app/config.py, los package.json, el CLI y la serie soportada de
README.md / README.es.md / SECURITY.md queden coherentes. `scripts/check_docs.py`
(y la puerta de lanzamiento) comprueban que lo estén.

Uso:  python scripts/sync_version.py [nueva_version]
      (sin argumento usa el contenido actual de VERSION)
"""
import re
import sys
from pathlib import Path
from datetime import datetime

ROOT = Path(__file__).resolve().parent.parent
VERSION_FILE = ROOT / "VERSION"


def main():
    if len(sys.argv) > 1:
        version = sys.argv[1].lstrip("v").strip()
        # N-02 (BASE-01): cualquier argumento se escribía como versión (p. ej. «--check» acababa en seis archivos).
        if not re.fullmatch(r"\d+\.\d+\.\d+(?:[-+.][0-9A-Za-z.]+)?", version):
            sys.exit(f"sync_version: «{sys.argv[1]}» no es una versión (se espera X.Y.Z). No se ha cambiado nada.")
        VERSION_FILE.write_text(version + "\n")
    else:
        version = VERSION_FILE.read_text().strip()

    build = datetime.now().strftime("%Y%m%d")

    # frontend/src/version.js
    vjs = ROOT / "frontend" / "src" / "version.js"
    if vjs.exists():
        s = vjs.read_text()
        s = re.sub(r"APP_VERSION = '[^']*'", f"APP_VERSION = '{version}'", s)
        s = re.sub(r"APP_BUILD = '[^']*'", f"APP_BUILD = '{build}'", s)
        vjs.write_text(s)
        print(f"✓ frontend/src/version.js → {version} (build {build})")

    # backend/app/config.py
    cfg = ROOT / "backend" / "app" / "config.py"
    if cfg.exists():
        s = cfg.read_text()
        s = re.sub(r'app_version: str = Field\(default="[^"]*"',
                   f'app_version: str = Field(default="{version}"', s)
        cfg.write_text(s)
        print(f"✓ backend/app/config.py → {version}")

    # frontend/package.json — se quedaba fuera de la sincronización, así que
    # divergía en silencio (llegó a estar en 2.2.0 con el resto en 1.0.0).
    pkg = ROOT / "frontend" / "package.json"
    if pkg.exists():
        s = pkg.read_text()
        s = re.sub(r'"version":\s*"[^"]*"', f'"version": "{version}"', s, count=1)
        pkg.write_text(s)
        print(f"✓ frontend/package.json → {version}")

    # frontend/package-lock.json: la raíz del lock (campo «version» y el paquete «») también lleva la versión de la app.
    lock = ROOT / "frontend" / "package-lock.json"
    if lock.exists():
        s = lock.read_text(encoding="utf-8")
        s = re.sub(r'^(  "version":\s*)"[^"]*"', lambda m: f'{m.group(1)}"{version}"', s, count=1, flags=re.M)
        s = re.sub(r'^(    "":\s*\{\n      "name": "[^"]*",\n      "version":\s*)"[^"]*"', lambda m: f'{m.group(1)}"{version}"', s, count=1, flags=re.M)
        lock.write_text(s, encoding="utf-8")
        print(f"✓ frontend/package-lock.json → {version}")

    # vscode-extension/package.json — misma versión que la app.
    ext = ROOT / "vscode-extension" / "package.json"
    if ext.exists():
        s = ext.read_text(encoding="utf-8")
        s = re.sub(r'"version":\s*"[^"]*"', f'"version": "{version}"', s, count=1)
        ext.write_text(s, encoding="utf-8")
        print(f"✓ vscode-extension/package.json → {version}")

    # cli/andromeda_cli.py — F71: imprimía 1.0.0 con la app en 1.1.0.
    cli = ROOT / "cli" / "andromeda_cli.py"
    if cli.exists():
        s = cli.read_text(encoding="utf-8")
        s = re.sub(r'^VERSION(\s*)= "[^"]*"', f'VERSION\\1= "{version}"', s, count=1, flags=re.M)
        cli.write_text(s, encoding="utf-8")
        print(f"✓ cli/andromeda_cli.py → {version}")

    # DOC-05: la serie soportada («X.Y.x») que citan los documentos publicados, entre <!-- version:series --> y <!-- /version -->.
    m = re.match(r"^(\d+)\.(\d+)", version)
    serie = f"{m.group(1)}.{m.group(2)}.x" if m else version
    for nombre in ("README.md", "README.es.md", "SECURITY.md"):
        doc = ROOT / nombre
        if doc.exists():
            s = doc.read_text(encoding="utf-8")
            n = re.sub(r"(<!--\s*version:series\s*-->).*?(<!--\s*/version\s*-->)", lambda mm: f"{mm.group(1)}{serie}{mm.group(2)}", s, flags=re.S)
            if n != s:
                doc.write_text(n, encoding="utf-8")
                print(f"✓ {nombre} → serie {serie}")

    print(f"\nVersión sincronizada: {version}")


if __name__ == "__main__":
    main()
