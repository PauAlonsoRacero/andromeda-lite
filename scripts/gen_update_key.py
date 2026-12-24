#!/usr/bin/env python3
"""Genera el par Ed25519 de firma de actualizaciones (la misma librería que usa core/update_verify).

    python scripts/gen_update_key.py --out /ruta/FUERA/del/repo/andromeda-update.key

· La clave PRIVADA (base64 de 32 bytes) se escribe SOLO en la ruta indicada, que debe quedar fuera del repositorio; se crea con
  permisos 0600 y no se sobrescribe. Guárdala en un gestor de secretos / el secreto `ANDROMEDA_UPDATE_SIGNING_KEY` del CI y borra el
  fichero del disco. Quien la tenga puede publicar actualizaciones en tu nombre.
· La clave PÚBLICA se imprime por pantalla: pégala en backend/app/core/update_keys.json  ->  {"keys": ["<pública>"]}.
Este script no modifica ningún fichero del repositorio. Pasos completos: docs/UPDATE-SIGNING.md
"""
from __future__ import annotations

import argparse
import base64
import os
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent


def generate() -> tuple[str, str]:
    """(privada_b64, pública_b64) de un par nuevo."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    k = Ed25519PrivateKey.generate()
    priv = k.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    pub = k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(priv).decode(), base64.b64encode(pub).decode()


def _dentro_del_repo(ruta: Path) -> bool:
    try:
        ruta.resolve().relative_to(RAIZ.resolve())
        return True
    except ValueError:
        return False


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True, help="ruta de la clave privada, FUERA del repositorio")
    a = ap.parse_args(argv)
    out = Path(a.out).expanduser()
    if _dentro_del_repo(out.parent / out.name):
        print("ERROR: la clave privada no puede guardarse dentro del repositorio.", file=sys.stderr)
        return 2
    if out.exists():
        print(f"ERROR: {out} ya existe; no se sobrescribe.", file=sys.stderr)
        return 2
    priv, pub = generate()
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(priv + "\n")
    try:
        os.chmod(out, 0o600)
    except OSError:
        pass
    print(f"Clave privada escrita en {out} (0600). AVISO: quien la tenga puede firmar actualizaciones; guárdala en un gestor de "
          "secretos y borra el fichero.")
    print("Clave pública (pégala en backend/app/core/update_keys.json):")
    print(f'{{"keys": ["{pub}"]}}')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
