#!/usr/bin/env python3
"""pin_redist_hash.py: calcula y escribe el SHA-256 de los redistribuibles de un lock (p. ej. packaging/ollama.lock.json).

Uso:  python scripts/pin_redist_hash.py packaging/ollama.lock.json [--check]

Descarga cada URL https del lock (solo las entradas con «url» y «filename»), calcula el SHA-256 en streaming y lo escribe
en «sha256». Con --check no escribe: falla (código 1) si algún hash está vacío o no coincide.
Es confianza en el primer uso (TOFU): el hash sale de lo que sirve hoy la URL oficial. Antes de publicar, contrástalo con
la página de la release del proveedor o con otra red. Requiere red.
"""
from __future__ import annotations

import hashlib
import json
import sys
import urllib.request
from pathlib import Path


def sha256_url(url: str, *, opener=urllib.request.urlopen) -> str:
    if not url.lower().startswith("https://"):
        raise SystemExit(f"ERROR: la URL debe ser https:// ({url!r})")
    h = hashlib.sha256()
    with opener(url, timeout=300) as r:
        for bloque in iter(lambda: r.read(1 << 20), b""):
            h.update(bloque)
    return h.hexdigest()


def main(argv: list[str]) -> int:
    args = [a for a in argv if not a.startswith("--")]
    check = "--check" in argv
    if len(args) != 1:
        print(__doc__)
        return 2
    ruta = Path(args[0])
    lock = json.loads(ruta.read_text(encoding="utf-8"))
    malos = 0
    for plataforma, entrada in lock.items():
        if not (isinstance(entrada, dict) and "url" in entrada and "filename" in entrada):
            continue
        real = sha256_url(entrada["url"])
        actual = (entrada.get("sha256") or "").strip().lower()
        if check:
            estado = "OK" if actual == real else ("VACIO" if not actual else "DISTINTO")
            malos += estado != "OK"
            print(f"{estado} {plataforma} {entrada['filename']} {real}")
        else:
            entrada["sha256"] = real
            print(f"escrito {plataforma} {entrada['filename']} sha256={real}")
    if not check:
        ruta.write_text(json.dumps(lock, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return 1 if malos else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
