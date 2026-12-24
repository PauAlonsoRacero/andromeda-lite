#!/usr/bin/env python3
"""VIS-03 — inventario de la escala tipográfica y de espaciado, migración exacta y regla anti-estilos-en-línea.

  scripts/design/type_scale.py            → escribe docs/dev/vis03-escala-tipografica.md (inventario)
  scripts/design/type_scale.py --migrate  → sustituye en las hojas los valores LITERALES que coinciden EXACTAMENTE con un token
                                     (12.5px → var(--fs-sm)…): cero cambio visual, comprobado con la línea base de 1.0/1.1
  scripts/design/type_scale.py --check    → falla si aparecen estilos en línea nuevos con tamaños o espacios literales en .jsx
                                     (tope en tests/manifests/estilos_inline.json) o si el inventario está desfasado
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "frontend/src"
STYLES = SRC / "styles"
REPORT = ROOT / "docs/dev/vis03-escala-tipografica.md"
TOPE = ROOT / "tests/manifests/estilos_inline.json"

FS = {"10.5px": "--fs-micro", "11.5px": "--fs-xs", "12.5px": "--fs-sm", "13.5px": "--fs-base", "15px": "--fs-md",
      "18px": "--fs-lg", "24px": "--fs-xl"}
LH = {"1.25": "--lh-tight", "1.45": "--lh-snug", "1.6": "--lh-body"}
FW = {"400": "--fw-regular", "500": "--fw-medium", "600": "--fw-semibold", "650": "--fw-strong", "700": "--fw-bold"}
PROPS = {"font-size": FS, "line-height": LH, "font-weight": FW}
INLINE = re.compile(r"(font-size|line-height|font-weight|padding(?:-\w+)?|margin(?:-\w+)?|gap)\s*:\s*[0-9.]+(px|rem|em)?(?![\w(-])")


def _decl(prop: str):
    # declaración completa `prop: valor` (o con !important), sin tocar calc() ni definiciones de tokens
    return re.compile(rf"(?<![\w-])({prop})(\s*:\s*)([0-9.]+(?:px)?)(\s*(?:!important)?\s*[;}}\n])")


def css_files():
    return sorted(STYLES.glob("*.css"), key=lambda f: f.name)      # mismo orden en Windows, que no distingue mayúsculas


def inventory() -> dict:
    out = {}
    for prop, toks in PROPS.items():
        lit, tok = Counter(), 0
        for f in css_files():
            t = f.read_text(encoding="utf-8")
            tok += len(re.findall(rf"(?<![\w-]){prop}\s*:\s*var\(--", t))
            for m in _decl(prop).finditer(t):
                lit[m.group(3)] += 1
        for f in SRC.rglob("*.jsx"):
            t = f.read_text(encoding="utf-8")
            tok += len(re.findall(rf"{prop}\s*:\s*var\(--", t))
        en_escala = sum(n for v, n in lit.items() if v in toks)
        out[prop] = {"tokens_usados": tok, "literales": sum(lit.values()), "literales_en_escala": en_escala,
                     "fuera_de_escala": dict(sorted(((v, n) for v, n in lit.items() if v not in toks), key=lambda x: -x[1]))}
    return out


def inline_counts() -> dict[str, int]:
    return {f.relative_to(ROOT).as_posix(): n for f in sorted(SRC.rglob("*.jsx"))
            if (n := sum(len(INLINE.findall(m)) for m in re.findall(r'style=(?:"[^"]*"|\{`[^`]*`\})', f.read_text(encoding="utf-8"))))}


def migrate() -> int:
    n = 0
    for f in css_files():
        t = f.read_text(encoding="utf-8")
        orig = t
        for prop, toks in PROPS.items():
            t = _decl(prop).sub(lambda m, toks=toks: (m.group(1) + m.group(2) + f"var({toks[m.group(3)]})" + m.group(4))
                                if m.group(3) in toks else m.group(0), t)
        if t != orig:
            n += sum(1 for a, b in zip(orig.splitlines(), t.splitlines(), strict=False) if a != b)
            f.write_text(t, encoding="utf-8")
    return n


def render(inv: dict, inl: dict) -> str:
    L = ["# VIS-03 · Escala tipográfica y de espaciado", "",
         "Generado por `scripts/design/type_scale.py` (no editar a mano).", "",
         "## Escala (tokens en `styles/index.css`, bloque «ESCALA TIPOGRÁFICA Y DE ESPACIADO»)", "",
         "| Familia | Tokens |", "|---|---|",
         "| Tamaño | " + " · ".join(f"`{t}` {v}" for v, t in FS.items()) + " |",
         "| Interlineado | " + " · ".join(f"`{t}` {v}" for v, t in LH.items()) + " |",
         "| Peso | " + " · ".join(f"`{t}` {v}" for v, t in FW.items()) + " |",
         "| Espacio | `--sp-1` 4px · `--sp-2` 8px · `--sp-3` 12px · `--sp-4` 16px · `--sp-5` 20px · `--sp-6` 24px · `--sp-8` 32px · `--sp-10` 40px |",
         "", "## Inventario", "",
         "| Propiedad | Usos con token | Literales restantes | Literales que coinciden con la escala | Fuera de escala (valor: usos) |",
         "|---|---|---|---|---|"]
    for p, d in inv.items():
        fuera = ", ".join(f"{v}: {n}" for v, n in list(d["fuera_de_escala"].items())[:12])
        L.append(f"| {p} | {d['tokens_usados']} | {d['literales']} | {d['literales_en_escala']} | {fuera} |")
    L += ["", "Los literales **fuera de escala** son reglas de 1.0/1.1: pasarlos al token más cercano cambiaría su aspecto, y "
          "VIS-03 lo prohíbe. Quedan registrados aquí. El código nuevo usa tokens y la regla de abajo impide añadir más.",
          "", "## Regla: estilos en línea", "",
          f"`--check` cuenta tamaños, pesos, interlineados y espacios literales en `style=` de los .jsx; el tope por "
          f"archivo está en `tests/manifests/estilos_inline.json` y solo puede bajar. Total actual: **{sum(inl.values())}** "
          f"en {len(inl)} archivos."]
    return "\n".join(L) + "\n"


def main(argv: list[str]) -> int:
    if "--migrate" in argv:
        print(f"líneas migradas: {migrate()}")
    inv, inl = inventory(), inline_counts()
    texto = render(inv, inl)
    if "--update-tope" in argv or not TOPE.exists():
        TOPE.write_text(json.dumps({"_nota": "VIS-03: tope de estilos en línea con valores literales por archivo; solo puede bajar.",
                                    "archivos": inl}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    if "--check" in argv:
        tope = json.loads(TOPE.read_text(encoding="utf-8"))["archivos"]
        malos = [f"{f}: {n} > {tope.get(f, 0)}" for f, n in inl.items() if n > tope.get(f, 0)]
        for m in malos:
            print("estilos en línea nuevos:", m)
        if REPORT.read_text(encoding="utf-8") != texto:
            print("informe desfasado: ejecuta scripts/design/type_scale.py")
            return 1
        return 1 if malos else 0
    REPORT.write_text(texto, encoding="utf-8")
    print(f"informe: {REPORT.relative_to(ROOT).as_posix()} · estilos en línea literales: {sum(inl.values())}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
