#!/usr/bin/env python3
"""P54 · valida los diagramas de docs/flows/*.md y comprueba que cada uno está registrado en docs/flows/CHANGELOG.md.

Uso: python scripts/render_flows.py [--update]
- Con mermaid-cli (`mmdc`) compila cada diagrama; sin él, comprobación simple (cabecera, flechas, corchetes equilibrados).
- Cada diagrama tiene un hash (sha256 de su texto, 12 caracteres). Si cambia y su hash no aparece en el changelog de
  flujos, falla: quien cambie un flujo debe documentarlo. `--update` añade las líneas que falten.
"""
from __future__ import annotations

import hashlib
import re
import shutil
import subprocess  # nosec B404 — solo mmdc sobre archivos temporales propios
import sys
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1] / "docs" / "flows"
CHANGELOG = RAIZ / "CHANGELOG.md"


def diagramas() -> dict[str, str]:
    out = {}
    for p in sorted(RAIZ.glob("*.md")):
        if p.name == "CHANGELOG.md":
            continue
        m = re.search(r"```mermaid\n(.*?)```", p.read_text(encoding="utf-8"), re.S)
        if m:
            out[p.name] = m.group(1)
    return out


def check_simple(src: str) -> list[str]:
    errores = []
    if not re.match(r"\s*(flowchart|graph)\s+(TD|LR|TB|RL|BT)\b", src):
        errores.append("falta la cabecera flowchart TD/LR")
    if "-->" not in src:
        errores.append("no hay flechas")
    for a, b in ("[]", "{}", "()"):
        if src.count(a) != src.count(b):
            errores.append(f"«{a}» y «{b}» desequilibrados")
    return errores


def compila(src: str) -> list[str]:
    mmdc = shutil.which("mmdc")
    if not mmdc:
        return check_simple(src)
    with tempfile.TemporaryDirectory() as d:
        entrada, salida = Path(d) / "f.mmd", Path(d) / "f.svg"
        entrada.write_text(src, encoding="utf-8")
        r = subprocess.run([mmdc, "-i", str(entrada), "-o", str(salida)], capture_output=True, text=True, timeout=120)  # nosec B603
        return [] if r.returncode == 0 and salida.exists() else [(r.stderr or r.stdout or "mmdc falló").strip()[-300:]]


def huella(src: str) -> str:
    return hashlib.sha256(src.encode("utf-8")).hexdigest()[:12]


def main(argv: list[str]) -> int:
    log = CHANGELOG.read_text(encoding="utf-8") if CHANGELOG.exists() else "# Cambios en los flujos\n"
    fallos, nuevos = [], []
    for nombre, src in diagramas().items():
        for e in compila(src):
            fallos.append(f"{nombre}: {e}")
        h = huella(src)
        if h not in log:
            nuevos.append(f"- {nombre} · {h}")
    if nuevos and "--update" in argv:
        CHANGELOG.write_text(log.rstrip("\n") + "\n" + "\n".join(nuevos) + "\n", encoding="utf-8")
        nuevos = []
    fallos += [f"diagrama cambiado sin anotar en docs/flows/CHANGELOG.md: {n}" for n in nuevos]
    for f in fallos:
        print("ERROR:", f)
    print(f"{len(diagramas())} diagramas · {'OK' if not fallos else f'{len(fallos)} errores'}")
    return 1 if fallos else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
