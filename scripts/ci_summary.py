#!/usr/bin/env python3
"""ci_summary.py — resumen estricto del CI (V2-CI-01).

Lee `NEEDS_JSON` (`${{ toJSON(needs) }}` del trabajo `summary`) y sale con 1 si ALGÚN trabajo no terminó en `success`.
`skipped`, `cancelled` y `failure` cuentan como fallo: un trabajo omitido (p. ej. porque lo que le precede falló) no es verde.
Sin entrada o con una entrada ilegible falla cerrado.
"""
from __future__ import annotations

import json
import os
import sys


def main() -> int:
    raw = os.environ.get("NEEDS_JSON", "")
    try:
        needs = json.loads(raw)
        resultados = {k: str(v.get("result", "?")) for k, v in needs.items()}
    except (ValueError, AttributeError):
        print("::error::CI Summary: NEEDS_JSON ausente o ilegible", file=sys.stderr)
        return 1
    if not resultados:
        print("::error::CI Summary: no hay trabajos que resumir", file=sys.stderr)
        return 1
    for nombre in sorted(resultados):
        print(f"{nombre:<18} {resultados[nombre]}")
    malos = {k: v for k, v in resultados.items() if v != "success"}
    if malos:
        print("::error::CI no verde: " + ", ".join(f"{k}={v}" for k, v in sorted(malos.items())))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
