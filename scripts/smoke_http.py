#!/usr/bin/env python3
"""REL-01 (Plan Maestro v10, G-058): prueba de humo HTTP que SÍ falla si el backend no responde.

Antes el CI hacía `curl -f … || echo "Backend not ready"`: nunca fallaba. Ahora:
  - espera hasta --timeout segundos a que la URL responda;
  - acepta solo los códigos de --ok (por defecto 200 y 503: /api/health da 503 «degradado» sin Ollama, que en el CI no
    existe, pero eso demuestra que el backend arrancó y contesta);
  - exige que el cuerpo sea JSON con la clave --key (un proxy o una página de error no cuentan).
Sale con 0 si todo está bien y con 1 si no. Solo usa la biblioteca estándar.

Uso: python scripts/smoke_http.py http://localhost:8000/api/health --timeout 60
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request


def check(url: str, ok: set[int], key: str) -> tuple[bool, str]:
    try:
        with urllib.request.urlopen(url, timeout=5) as r:      # noqa: S310 — URL que pasa el propio CI
            code, body = r.status, r.read(65536)
    except urllib.error.HTTPError as e:
        code, body = e.code, e.read(65536)
    except (urllib.error.URLError, OSError) as e:
        return False, f"sin respuesta: {e}"
    if code not in ok:
        return False, f"código {code} (se esperaba {sorted(ok)})"
    try:
        data = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        return False, f"código {code} pero el cuerpo no es JSON"
    if key and (not isinstance(data, dict) or key not in data):
        return False, f"código {code} pero falta la clave «{key}» en la respuesta"
    return True, f"código {code}"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("url")
    p.add_argument("--timeout", type=float, default=60.0)
    p.add_argument("--interval", type=float, default=1.0)
    p.add_argument("--ok", default="200,503", help="códigos aceptados, separados por comas")
    p.add_argument("--key", default="status", help="clave que debe traer el JSON ('' para no exigir ninguna)")
    a = p.parse_args(argv)
    ok = {int(x) for x in a.ok.split(",") if x.strip()}
    fin = time.monotonic() + a.timeout
    motivo = "sin intentos"
    while True:
        bien, motivo = check(a.url, ok, a.key)
        if bien:
            print(f"smoke OK: {a.url} → {motivo}")
            return 0
        if time.monotonic() >= fin:
            print(f"smoke FALLA tras {a.timeout:.0f} s: {a.url} → {motivo}", file=sys.stderr)
            return 1
        time.sleep(a.interval)


if __name__ == "__main__":
    sys.exit(main())
