#!/usr/bin/env python3
"""VIS-01 — congela las reglas de los diseños 1.0 y 1.1.

Toda hoja de estilos que NO es `design12.css` afecta (o puede afectar) a 1.0/1.1, así que se guarda un hash de sus
reglas normalizadas (sin comentarios ni espacios). Cambiar cualquiera exige actualizar el manifiesto a propósito:

    scripts/design_freeze.py --update   → reescribe tests/manifests/diseno_congelado.json
    scripts/design_freeze.py --check    → falla si una hoja cambió sin actualizar el manifiesto
También comprueba que design12.css solo contiene reglas bajo body.design-12, animaciones d12-* y variables --d12-*.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STYLES = ROOT / "frontend/src/styles"
MANIFEST = ROOT / "tests/manifests/diseno_congelado.json"
D12 = STYLES / "design12.css"
# Excepciones de ámbito en design12.css: componentes que solo existen por 1.2 (miniatura del selector e invitación)
D12_EXTRA = (r"^body \.d12-[a-z-]+( [a-z]+)?$", r"^body \.ap-prev-d12$")


def normalize(css: str) -> str:
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    return re.sub(r"\s+", " ", css).strip()


def hashes() -> dict[str, str]:
    return {p.name: hashlib.sha256(normalize(p.read_text(encoding="utf-8")).encode()).hexdigest()
            for p in sorted(STYLES.glob("*.css")) if p != D12}


def selectors(css: str) -> list[str]:
    """Selectores de nivel superior y dentro de @media (los @keyframes se tratan aparte)."""
    css = normalize(css)
    css = re.sub(r"@keyframes\s+[\w-]+\s*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", css)
    css = re.sub(r"@media[^{]*\{", "", css)
    out = []
    for m in re.finditer(r"([^{}]+)\{[^{}]*\}", css):
        for s in m.group(1).split(","):
            s = s.strip()
            if s:
                out.append(s)
    return out


def scope_errors() -> list[str]:
    src = D12.read_text(encoding="utf-8")
    errs = [f"selector fuera de body.design-12: {s}" for s in selectors(src)
            if not (s.startswith("body.design-12") or any(re.match(x, s) for x in D12_EXTRA))]
    errs += [f"animación sin prefijo d12-: {k}" for k in re.findall(r"@keyframes\s+([\w-]+)", src) if not k.startswith("d12-")]
    # Variables NUEVAS con prefijo --d12-; redefinir bajo body.design-12 un token que ya existe (p. ej. --text-3) sí vale
    existentes = set()
    for p in STYLES.glob("*.css"):
        if p != D12:
            existentes |= set(re.findall(r"(?<![\w-])(--[\w-]+)\s*:", normalize(p.read_text(encoding="utf-8"))))
    errs += [f"variable nueva sin prefijo --d12-: {v}" for v in re.findall(r"(?<![\w-])(--[\w-]+)\s*:", normalize(src))
             if not v.startswith("--d12-") and v not in existentes]
    return errs


def main(argv: list[str]) -> int:
    errs = scope_errors()
    for e in errs:
        print(e)
    if "--update" in argv:
        MANIFEST.write_text(json.dumps({"_nota": "VIS-01: hash de las reglas que afectan a 1.0/1.1. Actualizar solo a propósito.",
                                        "hojas": hashes()}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"manifiesto actualizado: {MANIFEST.relative_to(ROOT)}")
        return 1 if errs else 0
    actual, guardado = hashes(), json.loads(MANIFEST.read_text(encoding="utf-8"))["hojas"]
    cambios = sorted(k for k in set(actual) | set(guardado) if actual.get(k) != guardado.get(k))
    for k in cambios:
        print(f"hoja de 1.0/1.1 cambiada sin actualizar el manifiesto: {k}")
    return 1 if (errs or cambios) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
