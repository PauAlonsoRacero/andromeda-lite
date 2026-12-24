#!/usr/bin/env python3
"""F86 — genera los manifiestos de winget, Scoop y Homebrew a partir de VERSION y de SHA256SUMS.

    python scripts/gen_channel_manifests.py SHA256SUMS [--out dist/channels] [--check]

Los hashes salen del SHA256SUMS REAL de la release: si falta el hash de un archivo, el script falla (no se inventa
ninguno). No publica nada: el envío a winget-pkgs / un bucket de Scoop / un tap de Homebrew es manual (ver
packaging/channels/README.md). Requisitos de cada repositorio: sin verificar.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHAN = ROOT / "packaging" / "channels"
REPO = "PauAlonsoRacero/andromeda-lite"
FILES = {"WIN": "Andromeda-Setup-{v}.exe", "MAC": "Andromeda-macos.zip"}


def parse_sums(text: str) -> dict[str, str]:
    out = {}
    for ln in text.splitlines():
        m = re.fullmatch(r"([0-9a-fA-F]{64})\s+\*?(.+)", ln.strip())
        if m:
            out[Path(m.group(2)).name] = m.group(1).lower()
    return out


def render(version: str, sums: dict[str, str]) -> dict[str, str]:
    hashes = {}
    for key, tpl in FILES.items():
        name = tpl.format(v=version)
        if name not in sums:
            raise SystemExit(f"Falta el hash de {name} en SHA256SUMS: no se genera ningún manifiesto.")
        hashes[key] = sums[name]
    out = {}
    for tpl in sorted(CHAN.glob("*.tpl")):
        s = tpl.read_text(encoding="utf-8")
        for k, v in {"VERSION": version, "SHA256_WIN": hashes["WIN"].upper(), "SHA256_MAC": hashes["MAC"], "REPO": REPO}.items():
            s = s.replace("{{" + k + "}}", v)
        if "{{" in s:
            raise SystemExit(f"{tpl.name}: quedan marcadores sin sustituir")
        out[tpl.name[:-4]] = s
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("sums"); ap.add_argument("--out", default="dist/channels"); ap.add_argument("--version")
    a = ap.parse_args(argv)
    version = a.version or (ROOT / "VERSION").read_text().strip()
    res = render(version, parse_sums(Path(a.sums).read_text(encoding="utf-8")))
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    for name, body in res.items():
        (out / name).write_text(body, encoding="utf-8")
        print(f"✓ {out / name}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
