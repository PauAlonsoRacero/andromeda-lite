"""Prueba de los siete entornos (andromeda studio env-test): crear, editar, parche del chat, utilidad con «Aplicar», deshacer y rehacer,
reabrir la app y abrir cada exportación. Usa datos temporales y un motor simulado: no toca tus artefactos ni descarga modelos.
Sale con 0 si todo pasa. Ejemplos: env-test · env-test sheet slides · env-test --ui · env-test --json"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENTORNOS = ("docs", "slides", "sheet", "design", "data", "page", "whiteboard")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="andromeda studio env-test", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("entornos", nargs="*", metavar="entorno", help="solo estos: " + ", ".join(ENTORNOS))
    ap.add_argument("--ui", action="store_true", help="añade el recorrido en Chromium (necesita Playwright y la interfaz compilada)")
    ap.add_argument("--json", action="store_true", help="resultado en JSON")
    ap.add_argument("--timeout", type=int, default=300, help="segundos como máximo (300)")
    a = ap.parse_args(argv)
    malos = [e for e in a.entornos if e not in ENTORNOS]
    if malos:
        ap.error(f"entorno desconocido: {', '.join(malos)} (disponibles: {', '.join(ENTORNOS)})")
    elegidos = a.entornos or list(ENTORNOS)
    archivo = "tests/test_environments_e2e.py"
    pruebas = [f"{archivo}::{p}[{e}]" for e in elegidos for p in ("test_recorrido_completo", "test_un_parche_malo_no_toca_el_lienzo")]
    if a.ui:
        pruebas.append(f"{archivo}::test_interfaz_deshacer_rehacer_y_aplicar")
    t0 = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="andromeda-env-") as tmp:
        xml = Path(tmp) / "r.xml"
        cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-m", "e2e or not e2e", f"--junitxml={xml}", *pruebas]
        detalle = ""
        try:
            r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=a.timeout, check=False,
                               env={**os.environ, "PYTHONUTF8": "1"})
            codigo, detalle = r.returncode, (r.stdout + r.stderr)[-2500:]
        except subprocess.TimeoutExpired:
            codigo, detalle = 1, f"no terminó en {a.timeout} s"
        fallos: dict[str, list[str]] = {}
        vistos: set[str] = set()
        if xml.exists():
            for c in ET.parse(xml).getroot().iter("testcase"):                    # noqa: S314 — archivo que acaba de escribir pytest
                nombre = c.get("name") or ""
                clave = nombre.partition("[")[2].rstrip("]") or "interfaz"
                vistos.add(clave)
                malo = next((x for x in c if x.tag in ("failure", "error", "skipped")), None)
                if malo is not None:
                    fallos.setdefault(clave, []).append((malo.get("message") or malo.tag).splitlines()[0][:300])
    filas = [{"entorno": e, "ok": e in vistos and e not in fallos, **({"fallos": fallos[e]} if e in fallos else {})}
             for e in [*elegidos, *(["interfaz"] if a.ui else [])]]
    ok = codigo == 0 and all(f["ok"] for f in filas)
    seg = round(time.monotonic() - t0, 1)
    if a.json:
        print(json.dumps({"ok": ok, "segundos": seg, "entornos": filas, **({} if ok else {"detalle": detalle})}, ensure_ascii=False, indent=2))
    else:
        for f in filas:
            print(f"  {'✓' if f['ok'] else '✗'} {f['entorno']}" + "".join("\n      " + m for m in f.get("fallos", [])))
        print(f"{'Todo en orden' if ok else 'Hay fallos'} · {seg} s")
        if not ok and not fallos:
            print(detalle)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
