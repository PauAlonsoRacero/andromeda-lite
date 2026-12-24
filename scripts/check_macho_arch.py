#!/usr/bin/env python3
"""Comprueba la arquitectura de un binario Mach-O (6.3): ¿es arm64 nativo, x86_64 (correría bajo Rosetta) o universal?

Uso: python scripts/check_macho_arch.py dist/Andromeda.app/Contents/MacOS/Andromeda [--require arm64]
Lee solo la cabecera (sin dependencias, funciona en Linux). Código de salida 1 si no cumple `--require`.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

CPU = {0x0100000C: "arm64", 0x01000007: "x86_64", 0x0000000C: "arm", 0x00000007: "i386"}
MAGIC_THIN = {0xFEEDFACF: "<", 0xCFFAEDFE: ">"}          # 64 bits (little/big visto desde nuestro unpack "<")
FAT = {0xCAFEBABE: False, 0xCAFEBABF: True}               # fat 32 / fat 64 (cabecera siempre big-endian)


def archs(path: str | Path) -> list[str]:
    with open(path, "rb") as f:
        head = f.read(4096)
    if len(head) < 8:
        raise ValueError("archivo demasiado corto para ser Mach-O")
    magic_be = struct.unpack(">I", head[:4])[0]
    if magic_be in FAT:
        n = struct.unpack(">I", head[4:8])[0]
        if n > 16:
            raise ValueError("cabecera fat no válida")
        size = 32 if FAT[magic_be] else 20
        out = []
        for i in range(n):
            cpu = struct.unpack(">I", head[8 + i * size: 12 + i * size])[0]
            out.append(CPU.get(cpu, f"cpu:{cpu:#x}"))
        return out
    magic_le = struct.unpack("<I", head[:4])[0]
    if magic_le == 0xFEEDFACF:
        return [CPU.get(struct.unpack("<I", head[4:8])[0], "desconocida")]
    if magic_le == 0xFEEDFACE:
        return [CPU.get(struct.unpack("<I", head[4:8])[0], "desconocida")]
    raise ValueError("no es un binario Mach-O")


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    req = argv[argv.index("--require") + 1] if "--require" in argv else None
    try:
        a = archs(argv[0])
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}")
        return 2
    print(f"{argv[0]}: {', '.join(a)}")
    if req and a != [req]:
        print(f"FALLA: se exigía solo {req} (nativo, sin Rosetta)")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
