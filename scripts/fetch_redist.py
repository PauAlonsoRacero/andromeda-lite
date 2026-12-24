#!/usr/bin/env python3
"""fetch_redist.py — descarga un redistribuible y VERIFICA su SHA-256 (F83).

Uso:  python scripts/fetch_redist.py packaging/ollama.lock.json windows packaging/redist

Falla (código 1) si el hash del lock está vacío o no coincide con lo descargado;
en ese caso el archivo descargado se borra. Sin hash no hay instalador.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import urllib.request
from pathlib import Path


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for bloque in iter(lambda: f.read(1 << 20), b""):
            h.update(bloque)
    return h.hexdigest()


def fetch(lock_path: Path, plataforma: str, destino_dir: Path, *, opener=urllib.request.urlopen) -> Path:
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    entrada = lock[plataforma]
    esperado = (entrada.get("sha256") or "").strip().lower()
    if not esperado:
        raise SystemExit(
            f"ERROR: {lock_path} no tiene sha256 para «{plataforma}». Descarga {entrada['url']}, "
            f"calcula su SHA-256 (sha256sum / Get-FileHash) y pégalo en el lock. No se publica sin hash.")
    if not str(entrada.get("url", "")).lower().startswith("https://"):
        raise SystemExit(f"ERROR: {lock_path} «{plataforma}»: la URL debe ser https:// (se rechaza {entrada.get('url')!r}).")
    destino_dir.mkdir(parents=True, exist_ok=True)
    destino = destino_dir / entrada["filename"]
    # DBG-046: se descarga a «.part» y solo se renombra al nombre final cuando el SHA-256 coincide; ante cualquier fallo se borra.
    parcial = destino.with_name(destino.name + ".part")
    try:
        with opener(entrada["url"], timeout=300) as r, parcial.open("wb") as f:
            while True:
                bloque = r.read(1 << 20)
                if not bloque:
                    break
                f.write(bloque)
        real = sha256_of(parcial)
        if real != esperado:
            raise SystemExit(f"ERROR: el SHA-256 de {entrada['filename']} no coincide.\n"
                             f"  esperado: {esperado}\n  obtenido: {real}\nSe ha borrado el archivo.")
        os.replace(parcial, destino)
    except BaseException:
        parcial.unlink(missing_ok=True)
        raise
    print(f"OK {entrada['filename']} {lock.get('version', '?')} sha256={real}")
    return destino


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    fetch(Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]))
