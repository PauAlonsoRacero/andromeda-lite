#!/usr/bin/env python3
"""UX-014: auditoría de `border-radius` en frontend/src/styles.

Escala de tokens (definida en index.css :root): --rad-xs 4px · --rad-sm 6px · --rad-md 8px · --rad-base 10px · --rad-lg 12px ·
--rad-xl 14px · --rad-2xl 16px · --rad-3xl 18px · --rad-4xl 20px (tarjetas y ventanas de 1.2) · --rad-pill 999px · --rad-round 50%. Un valor literal igual a un token es «tokenizable»; uno
que no coincide con ninguno es «huérfano».

  python scripts/qa/css_radius_audit.py            # informe: valor → nº y selectores
  python scripts/qa/css_radius_audit.py --apply    # sustituye los literales tokenizables (mismo valor: sin cambio visual)
  python scripts/qa/css_radius_audit.py --check    # falla si queda algún tokenizable o si los huérfanos superan el techo

El techo de huérfanos vive en tests/manifests/css_radius.json y solo puede bajar (hay radios de 1.0/1.1 que no encajan en la
escala y no se cambian para no alterar diseños congelados). Solo se tocan declaraciones de un único valor.
"""
from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
ESTILOS = RAIZ / "frontend" / "src" / "styles"
MANIFIESTO = RAIZ / "tests" / "manifests" / "css_radius.json"
TOKENS = {"4px": "--rad-xs", "6px": "--rad-sm", "8px": "--rad-md", "10px": "--rad-base", "12px": "--rad-lg",
          "14px": "--rad-xl", "16px": "--rad-2xl", "18px": "--rad-3xl", "20px": "--rad-4xl", "999px": "--rad-pill", "50%": "--rad-round"}
DECL = re.compile(r"(border-radius\s*:\s*)([^;{}]+?)(\s*(?:!important)?\s*)(?=[;}])")


def _sin_comentarios(css: str) -> str:
    return re.sub(r"/\*.*?\*/", lambda m: " " * len(m.group()), css, flags=re.S)


def declaraciones():
    """(hoja, selector, valor, inicio, fin del valor) de cada border-radius fuera de comentarios."""
    for hoja in sorted(ESTILOS.glob("*.css")):
        css = hoja.read_text(encoding="utf-8")
        limpio = _sin_comentarios(css)
        for m in DECL.finditer(limpio):
            antes = limpio[:m.start()]
            sel = antes[antes.rfind("}") + 1:].split("{")[0].strip().split("\n")[-1][:80] if "{" in antes else ""
            valor = m.group(2).strip()
            if valor.endswith("!important"):
                valor = valor[:-10].strip()
            yield hoja, sel, valor, m.start(2), m.start(2) + len(m.group(2).rstrip())


def informe() -> dict:
    tok, huer = defaultdict(list), defaultdict(list)
    for hoja, sel, valor, *_ in declaraciones():
        if valor.startswith("var(") or valor in ("0", "inherit", "initial", "unset"):
            continue
        (tok if valor in TOKENS else huer)[valor].append(f"{hoja.name}: {sel}")
    return {"tokenizables": dict(tok), "huerfanos": dict(huer)}


def aplicar() -> int:
    n = 0
    for hoja in sorted(ESTILOS.glob("*.css")):
        css = hoja.read_text(encoding="utf-8")
        cambios = [(a, b, v) for h, _s, v, a, b in declaraciones() if h == hoja and v in TOKENS]
        for a, b, v in sorted(cambios, reverse=True):
            original = css[a:b]
            css = css[:a] + original.replace(v, f"var({TOKENS[v]})", 1) + css[b:]
            n += 1
        hoja.write_text(css, encoding="utf-8")
    return n


def n_huerfanos(r: dict) -> int:
    return sum(len(v) for v in r["huerfanos"].values())


def main(argv: list[str]) -> int:
    r = informe()
    if "--apply" in argv:
        print(f"Sustituidos {aplicar()} literales por tokens")
        return 0
    if "--check" in argv:
        techo = json.loads(MANIFIESTO.read_text(encoding="utf-8"))["techo_huerfanos"]
        errores = []
        if r["tokenizables"]:
            errores.append(f"literales con token disponible: {sorted(r['tokenizables'])} (python scripts/qa/css_radius_audit.py --apply)")
        if n_huerfanos(r) > techo:
            errores.append(f"radios huérfanos {n_huerfanos(r)} > techo {techo}")
        print("\n".join(errores) or "OK")
        return 1 if errores else 0
    for clase in ("tokenizables", "huerfanos"):
        print(f"## {clase}")
        for v, sels in sorted(r[clase].items(), key=lambda x: -len(x[1])):
            print(f"{v:>10}  ×{len(sels):<4} {sels[0]}")
    print(f"huérfanos: {n_huerfanos(r)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
