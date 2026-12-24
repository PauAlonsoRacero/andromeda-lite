#!/usr/bin/env python3
"""gen_third_party.py — regenera THIRD_PARTY_LICENSES.md (F84) y avisa de copyleft (C68).

Fuentes:
  · Python: la unión de los locks de servidor y escritorio (backend/locks/{server,desktop}-*.txt), con los
    metadatos instalados; si un paquete es de otra plataforma (pythonnet, pyobjc…) se consulta PyPI al regenerar.
  · npm: dependencias de PRODUCCIÓN de frontend/package-lock.json (+ node_modules).
  · Componentes empaquetados que no son paquetes: Ollama (MIT) y la fuente Vera de reportlab.

Uso:  python scripts/gen_third_party.py            # reescribe THIRD_PARTY_LICENSES.md
      python scripts/gen_third_party.py --check    # sale con 1 si hay copyleft sin ADR
"""
from __future__ import annotations

import importlib.metadata as md
import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "THIRD_PARTY_LICENSES.md"
COPYLEFT = re.compile(r"\b(A?GPL(?:v?\d)?|LGPL(?:v?\d)?|SSPL|EUPL|CC-BY-NC|BUSL|Commons Clause)\b", re.I)
# Excepciones documentadas (ADR). Sólo licencias «A OR B» donde se elige la no-fuerte.
ADR_ALLOWED: set[str] = {"tld", "pyinstaller", "pyinstaller-hooks-contrib"}   # ADR-005, ADR-017


def _norm(n: str) -> str:
    return re.sub(r"[-_.]+", "-", n).lower()


# Licencia que PyPI no declara en los metadatos y se comprobó en el repositorio del proyecto.
LICENCIAS_CONOCIDAS = {"clr-loader": "MIT"}
LOCK_LINE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;\\]+)")


def lock_packages() -> dict[str, tuple[str, str]]:
    """Paquetes de los locks que se distribuyen (servidor + escritorio, las tres plataformas)."""
    nombres: dict[str, tuple[str, str]] = {}
    for f in sorted((ROOT / "backend" / "locks").glob("*.txt")):
        if f.name.startswith(("dev-", "e2e-")):      # los de desarrollo y pruebas de interfaz no se distribuyen
            continue
        for linea in f.read_text(encoding="utf-8").splitlines():
            m = LOCK_LINE.match(linea.strip())
            if m:
                nombres[_norm(m.group(1))] = (m.group(1), m.group(2))
    return nombres


def _pypi_license(n: str, v: str) -> str:
    try:
        with urllib.request.urlopen(f"https://pypi.org/pypi/{n}/{v}/json", timeout=15) as r:
            info = json.loads(r.read().decode())["info"]
    except Exception:                                          # noqa: BLE001
        return "DESCONOCIDA"
    lic = (info.get("license_expression") or "").strip()
    if not lic:
        clasif = [c.split("::")[-1].strip() for c in (info.get("classifiers") or []) if c.startswith("License ::")]
        lic = "; ".join(x for x in clasif if x != "OSI Approved") or (info.get("license") or "").strip().splitlines()[0][:80] \
            if (info.get("license") or "").strip() or clasif else ""
    return lic or "DESCONOCIDA"


def python_deps(online: bool = False) -> list[tuple[str, str, str]]:
    nombres = lock_packages()
    filas = []
    instalados = {_norm(d.metadata["Name"]): d for d in md.distributions()}
    for clave, (n, v) in sorted(nombres.items()):
        d = instalados.get(clave)
        lic = "DESCONOCIDA"
        if d is not None:
            meta = d.metadata
            lic = (meta.get("License-Expression") or "").strip()
            if not lic:
                clasif = [c.split("::")[-1].strip() for c in (meta.get_all("Classifier") or [])
                          if c.startswith("License ::") and "OSI Approved" not in c.split("::")[-1]]
                lic = "; ".join(clasif) or (meta.get("License") or "").strip().splitlines()[0][:80] \
                    if (meta.get("License") or "").strip() else "; ".join(clasif)
            lic = lic or "DESCONOCIDA"
        elif online:
            lic = LICENCIAS_CONOCIDAS.get(clave) or _pypi_license(n, v)
        filas.append((n, v, lic))
    return filas


def npm_deps() -> list[tuple[str, str, str]]:
    lockf = ROOT / "frontend" / "package-lock.json"
    lock = json.loads(lockf.read_text(encoding="utf-8"))
    filas = []
    for ruta, info in sorted(lock.get("packages", {}).items()):
        if not ruta or info.get("dev") or info.get("devOptional"):
            continue
        nombre = ruta.split("node_modules/")[-1]
        lic = info.get("license")
        if not lic:
            pj = ROOT / "frontend" / ruta / "package.json"
            if pj.exists():
                lic = json.loads(pj.read_text(encoding="utf-8")).get("license")
        if isinstance(lic, dict):
            lic = lic.get("type")
        filas.append((nombre, info.get("version", "?"), str(lic or "DESCONOCIDA")))
    return filas


EXTRA = [
    ("Ollama", "ver packaging/ollama.lock.json", "MIT", "Se instala como programa aparte; no se enlaza."),
    ("Piper (voz neuronal)", "descarga opcional, versión fijada en tts_neural.py", "MIT (incluye espeak-ng, GPL-3.0)", "Programa aparte que el usuario descarga con consentimiento; no va en el instalable ni se enlaza."),
    ("Bitstream Vera (fuente, vía reportlab)", "—", "Bitstream Vera License",
     "Se incrusta en los PDF generados; permite uso y redistribución."),
]


def render() -> str:
    py, js = python_deps(online=True), npm_deps()
    L = ["# Licencias de terceros", "",
         "Andromeda Lite es MIT (ver `LICENSE`). Este archivo lo genera `scripts/gen_third_party.py`; "
         "**no lo edites a mano**. Python: según `backend/locks/` (servidor y escritorio); npm: dependencias de producción.", "",
         "## Python", "", "| Paquete | Versión | Licencia |", "|---|---|---|"]
    L += [f"| {n} | {v} | {l} |" for n, v, l in py]
    L += ["", "## npm (producción)", "", "| Paquete | Versión | Licencia |", "|---|---|---|"]
    L += [f"| {n} | {v} | {l} |" for n, v, l in js]
    L += ["", "## Componentes incluidos o instalados aparte", "", "| Componente | Versión | Licencia | Nota |", "|---|---|---|---|"]
    L += [f"| {a} | {b} | {c} | {d} |" for a, b, c, d in EXTRA]
    L += [""]
    return "\n".join(L)


def copyleft_found() -> list[str]:
    malos = []
    for n, v, l in python_deps() + npm_deps():
        if COPYLEFT.search(l) and n not in ADR_ALLOWED:
            malos.append(f"{n} {v}: {l}")
    return malos


if __name__ == "__main__":
    malos = copyleft_found()
    if "--check" in sys.argv:
        for m in malos:
            print("COPYLEFT:", m)
        sys.exit(1 if malos else 0)
    OUT.write_text(render(), encoding="utf-8")
    print(f"escrito {OUT.name}")
    for m in malos:
        print("AVISO copyleft sin ADR:", m)
