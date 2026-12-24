#!/usr/bin/env python3
"""Generador de imágenes FALSO para los tests (9.5). El prompt controla el comportamiento: «lento» espera, «falla» sale con 3."""
import argparse
import struct
import sys
import time
import zlib

ap = argparse.ArgumentParser()
for f in ("-m", "-p", "-o", "-W", "-H", "--seed", "--steps"):
    ap.add_argument(f)
a = ap.parse_args()
print("loading", a.m, flush=True)
if "lento" in a.p:
    time.sleep(30)
if "falla" in a.p:
    print("boom", flush=True)
    sys.exit(3)
w, h = 8, 8
raw = b"".join(b"\x00" + b"\x40\x80\xc0" * w for _ in range(h))


def ch(t, d):
    return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)


open(a.o, "wb").write(b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + ch(b"IDAT", zlib.compress(raw)) + ch(b"IEND", b""))
