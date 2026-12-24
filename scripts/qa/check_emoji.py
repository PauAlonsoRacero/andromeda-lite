#!/usr/bin/env python3
"""UX-014: emojis en la interfaz (frontend/src: .js/.jsx/.mjs/.css, i18n incluido; comentarios fuera).

La interfaz usa iconos SVG del set común (components/Icon.jsx), no emojis. Los signos tipográficos de la lista blanca
(✓ ✕ ★ ⌘ ⏸ …) no cuentan. Ratchet: tests/manifests/emoji_baseline.json guarda cuántos quedan por archivo; ningún archivo
puede superar su cifra y un archivo que no está en la lista debe tener 0.

  python scripts/qa/check_emoji.py            # lista archivo: nº y los emojis
  python scripts/qa/check_emoji.py --check    # falla si sube algún archivo
  python scripts/qa/check_emoji.py --update   # reescribe la línea base (solo para bajarla)
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
SRC = RAIZ / "frontend" / "src"
BASE = RAIZ / "tests" / "manifests" / "emoji_baseline.json"
EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿⌀-⏿⬀-⯿]️?")
PERMITIDOS = set("✓✔✕✖✗✱★☆⌘⎘✎⏮⏭⏸⏯⬇⬆❐✦⬡⌫⌥⇧⏎")


def _sin_comentarios(txt: str) -> str:
    txt = re.sub(r"/\*.*?\*/", "", txt, flags=re.S)
    txt = re.sub(r"\{/\*.*?\*/\}", "", txt, flags=re.S)
    return re.sub(r"(^|\s)//[^\n]*", r"\1", txt)


def contar() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for f in sorted(SRC.rglob("*")):
        if f.suffix not in (".js", ".jsx", ".mjs", ".css") or not f.is_file():
            continue
        vistos = [m.group() for m in EMOJI.finditer(_sin_comentarios(f.read_text(encoding="utf-8", errors="ignore")))
                  if m.group()[0] not in PERMITIDOS]
        if vistos:
            out[f.relative_to(RAIZ).as_posix()] = vistos
    return out


def errores(actual: dict[str, list[str]], base: dict[str, int]) -> list[str]:
    return [f"{f}: {len(v)} emojis > {base.get(f, 0)} ({''.join(sorted(set(v)))})"
            for f, v in actual.items() if len(v) > base.get(f, 0)]


def main(argv: list[str]) -> int:
    actual = contar()
    if "--update" in argv:
        BASE.write_text(json.dumps({"_nota": "UX-014: emojis que quedan por archivo; solo puede bajar.",
                                    "archivos": {f: len(v) for f, v in actual.items()}}, ensure_ascii=False, indent=1) + "\n",
                        encoding="utf-8")
        print(f"Línea base: {sum(len(v) for v in actual.values())} en {len(actual)} archivos")
        return 0
    if "--check" in argv:
        e = errores(actual, json.loads(BASE.read_text(encoding="utf-8"))["archivos"])
        print("\n".join(e) or "OK")
        return 1 if e else 0
    for f, v in sorted(actual.items(), key=lambda x: -len(x[1])):
        print(f"{len(v):4}  {f}  {''.join(sorted(set(v)))}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
