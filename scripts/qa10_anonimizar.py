#!/usr/bin/env python3
"""qa10_anonimizar.py — QA-10: copia anonimizada de una carpeta de datos REAL para probar migraciones sin exponer contenido.

  scripts/qa10_anonimizar.py <carpeta_de_datos> <carpeta_salida>

Nunca modifica el origen. Conserva la FORMA (claves, roles, longitudes, ids, fechas, números, booleanos, idioma, tema) y
sustituye el texto libre por relleno determinista de la misma longitud. Los valores de claves sensibles (token, secret,
password, key, auth, cookie, email…) se reemplazan siempre. Solo procesa los JSON de primer nivel; no copia secretos
(`mcp_secrets*`, `credentials*`, `security*`, `cloud_session*`), la memoria ni las bases de datos: las bases SQLite se
anonimizan abriendo una COPIA y reescribiendo columnas de texto (excepto ids y nombres de esquema).
Uso en una prueba de actualización: copia la carpeta real a un lugar temporal, anonimiza, arranca la versión nueva sobre la salida.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
import sys
from pathlib import Path

SENSIBLES = re.compile(r"token|secret|password|passwd|key|auth|cookie|email|mail|phone|dni|iban", re.I)
NO_COPIAR = re.compile(r"^(mcp_secrets|credentials|security|cloud_session)", re.I)
CONSERVAR = {"id", "role", "type", "kind", "lang", "language", "theme", "model", "state", "status", "version", "createdAt", "updatedAt",
             "created_at", "updated_at", "name_id", "conversation_id", "project_id", "idx", "seq", "hash"}
ALFABETO = "abcdefghijklmnopqrstuvwxyz"


def _relleno(texto: str, sal: str = "") -> str:
    """Misma longitud y mismos saltos de línea y espacios; letras y dígitos sustituidos de forma determinista."""
    h = hashlib.sha256((sal + texto).encode("utf-8", "replace")).digest()
    out = []
    for i, ch in enumerate(texto):
        if ch.isspace():
            out.append(ch)
        else:
            out.append(ALFABETO[(h[i % len(h)] + i) % len(ALFABETO)])
    return "".join(out)


def _anon(o, clave: str = ""):
    if isinstance(o, dict):
        return {k: _anon(v, k) for k, v in o.items()}
    if isinstance(o, list):
        return [_anon(v, clave) for v in o]
    if isinstance(o, str):
        if SENSIBLES.search(clave):
            return "[anonimizado]"
        return o if clave in CONSERVAR or clave.startswith("andromeda_") and len(o) < 16 else _relleno(o)
    return o                                              # números, booleanos y null conservan su forma


def anonimizar(origen: Path, destino: Path) -> dict:
    """Devuelve un resumen {archivo: n}. Idempotente y determinista; el origen no se modifica."""
    origen, destino = Path(origen), Path(destino)
    destino.mkdir(parents=True, exist_ok=True)
    resumen = {}
    for f in sorted(origen.iterdir()):
        if not f.is_file() or NO_COPIAR.match(f.name):
            continue
        if f.suffix == ".json":
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            (destino / f.name).write_text(json.dumps(_anon(data), ensure_ascii=False, indent=1), encoding="utf-8")
            resumen[f.name] = 1
        elif f.suffix == ".db" and f.name.startswith("chats"):
            dst = destino / f.name
            shutil.copy2(f, dst)
            con = sqlite3.connect(dst)
            n = 0
            try:
                for (tabla,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
                    if "fts" in tabla.lower():
                        continue
                    cols = [(r[1], r[2]) for r in con.execute(f'PRAGMA table_info("{tabla}")') if (r[2] or "").upper().startswith(("TEXT", "VARCHAR"))
                            and r[1] not in CONSERVAR and not r[1].endswith("_id") and r[1] != "id"]
                    for col, _ in cols:
                        for rid, val in con.execute(f'SELECT rowid, "{col}" FROM "{tabla}"').fetchall():
                            if isinstance(val, str) and val:
                                con.execute(f'UPDATE "{tabla}" SET "{col}"=? WHERE rowid=?', (_relleno(val), rid))
                                n += 1
                con.commit()
            finally:
                con.close()
            resumen[f.name] = n
    return resumen


def main(argv: list[str] | None = None) -> int:
    a = sys.argv[1:] if argv is None else argv
    if len(a) != 2:
        print(__doc__)
        return 2
    print(json.dumps(anonimizar(Path(a[0]), Path(a[1])), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
