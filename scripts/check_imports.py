#!/usr/bin/env python3
"""check_imports.py — ¿se pueden importar las dependencias? Lista las que faltan, separando críticas de opcionales.

Uso:  python scripts/check_imports.py        (código de salida 1 si falta alguna CRÍTICA)
"""
from __future__ import annotations

import importlib
import sys

CRITICAL = ["fastapi", "uvicorn", "httpx", "pydantic", "pydantic_settings", "starlette", "yaml", "multipart", "cryptography"]
OPTIONAL = {
    "desktop (ventana)": ["webview"],
    "voz / dictado": ["faster_whisper", "onnxruntime", "av"],
    "extras": ["duckdb", "pptx", "openpyxl", "docx", "reportlab", "pdfplumber", "lxml"],
    "tests": ["pytest", "pytest_asyncio", "xdist"],
    "e2e (navegador)": ["playwright"],
}


def missing(mods: list[str]) -> list[str]:
    out = []
    for m in mods:
        try:
            importlib.import_module(m)
        except Exception:                                   # noqa: BLE001 — cualquier fallo de importación cuenta como «falta»
            out.append(m)
    return out


def main() -> int:
    falta = missing(CRITICAL)
    print(f"Críticas: {'todas disponibles' if not falta else 'FALTAN ' + ', '.join(falta)}")
    for grupo, mods in OPTIONAL.items():
        f = missing(mods)
        print(f"  {grupo}: {'ok' if not f else 'faltan ' + ', '.join(f)}")
    return 1 if falta else 0


if __name__ == "__main__":
    sys.exit(main())
