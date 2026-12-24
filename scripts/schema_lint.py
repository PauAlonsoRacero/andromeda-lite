#!/usr/bin/env python3
"""scripts/schema_lint.py — AND-89: guardián de CI del linter de esquemas/descripciones de las herramientas NATIVAS.

  python scripts/schema_lint.py --check            # falla (1) si hay un ERROR nuevo fuera de docs/dev/schema-lint-baseline.json
  python scripts/schema_lint.py --check --strict   # también falla con avisos nuevos
  python scripts/schema_lint.py --update-baseline  # reescribe el baseline con lo de hoy (deuda registrada; solo con decisión)
  python scripts/schema_lint.py --list             # todos los hallazgos
Solo informa: no toca ninguna descripción ni esquema (preservar el prefijo KV).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "backend"))
BASELINE = RAIZ / "docs" / "dev" / "schema-lint-baseline.json"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--update-baseline", action="store_true")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--baseline", default=str(BASELINE))
    a = ap.parse_args(argv)
    from app.mcp import schema_lint as sl
    from app.control_plane.tool_registry import build_registry

    registry = build_registry(run_command=True, vision=True, images=True)
    hallazgos = sl.lint_tools(registry.get(name) for name in registry.names())
    if a.update_baseline:
        claves = sorted({f.key for f in hallazgos})
        Path(a.baseline).write_text(json.dumps({"_doc": "AND-89: deuda ACTUAL del linter para herramientas nativas (clave tool|regla|campo). "
                                                "Solo se retiran entradas al mejorar; una herramienta nueva debe nacer sin hallazgos.",
                                                "findings": claves}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"baseline escrito: {len(claves)} entradas")
        return 0
    base = sl.load_baseline(Path(a.baseline))
    if a.list:
        for f in hallazgos:
            print(f"{f.tool}: [{f.rule}] {f.field}: {f.msg}" + ("  (baseline)" if f.key in base else ""))
    nuevos = sl.failing(hallazgos, base, strict=a.strict)
    viejas = sorted(base - {f.key for f in hallazgos})
    for f in nuevos:
        print(f"NUEVO {f.tool}: [{f.rule}] {f.field}: {f.msg}")
    if viejas:
        print(f"aviso: {len(viejas)} entradas del baseline ya no se producen; retíralas (--update-baseline)")
    print(f"schema_lint: {len(hallazgos)} hallazgos, {len(base)} en baseline, {len(nuevos)} nuevos que fallan")
    return 1 if a.check and nuevos else 0


if __name__ == "__main__":
    sys.exit(main())
