"""eval/uso_real.py — resumen del USO REAL del agente por modelo (caja negra, solo metadatos) y contraste con la etiqueta «nativo».

Uso:  python -m eval.uso_real                       # últimos 7 días, carpeta de datos de la app
      python -m eval.uso_real --dias 30 --modelo gemma4:12b
      python -m eval.uso_real --datos /ruta/a/datos --json
Lee `<datos>/agent_spans.db` en solo lectura. No contiene mensajes, argumentos ni resultados.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core import model_class as MC  # noqa: E402
from app.core.paths import data_dir  # noqa: E402
from app.metrics import uso_real as UR  # noqa: E402


def _nativos(datos: Path) -> set[str]:
    try:
        perfiles = json.loads((datos / "model_profiles.json").read_text("utf-8"))
    except (OSError, ValueError):
        return set()
    out = set()
    for m in perfiles:
        reg = MC.auditoria_de(m, perfiles)            # caducada (digest/harness) = ya no es «nativo»
        if reg and reg.get("nativo") and not reg.get("expired"):
            out.add(m)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--datos", help="carpeta de datos (por defecto, la de la app)")
    ap.add_argument("--dias", type=float, default=7.0)
    ap.add_argument("--modelo")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    datos = Path(a.datos).expanduser() if a.datos else data_dir()
    res = UR.resumen(datos / "agent_spans.db", UR.desde_dias(a.dias), a.modelo)
    nat = _nativos(datos)
    if a.json:
        print(json.dumps({**res, "hallazgos": UR.hallazgos(res, nat)}, ensure_ascii=False, indent=2))
    else:
        print(f"# Uso real del agente · últimos {a.dias:g} días · {datos}\n\n{UR.tabla_md(res, nat)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
