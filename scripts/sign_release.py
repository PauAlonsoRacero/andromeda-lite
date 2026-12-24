#!/usr/bin/env python3
"""REL-04/05 — firma de las releases con Ed25519.

    python scripts/sign_release.py keygen --out /ruta/fuera/del/repo/clave-privada.b64
        Genera el par de claves. Imprime la clave PÚBLICA (para backend/app/core/update_keys.json) y guarda la privada FUERA del repositorio
        (se niega a escribir dentro). La privada se copia al secreto del repositorio `ANDROMEDA_UPDATE_SIGNING_KEY` y se borra del disco.
    python scripts/sign_release.py sign SHA256SUMS
        Escribe SHA256SUMS.sig. La clave privada se lee SOLO de la variable de entorno ANDROMEDA_UPDATE_SIGNING_KEY (base64 de 32 bytes).
    python scripts/sign_release.py verify SHA256SUMS [SHA256SUMS.sig]
        Comprueba la firma con las claves públicas de update_keys.json (el mismo código que usa la aplicación).
"""
from __future__ import annotations

import argparse
import base64
import os
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "backend"))


def _priv():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    raw = os.environ.get("ANDROMEDA_UPDATE_SIGNING_KEY", "").strip()
    if not raw:
        raise SystemExit("Falta la variable ANDROMEDA_UPDATE_SIGNING_KEY (secreto del CI): no se firma ni se simula.")
    try:
        return Ed25519PrivateKey.from_private_bytes(base64.b64decode(raw, validate=True))
    except ValueError as exc:
        raise SystemExit("ANDROMEDA_UPDATE_SIGNING_KEY no es una clave Ed25519 en base64 de 32 bytes.") from exc


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    k = sub.add_parser("keygen")
    k.add_argument("--out", required=True)
    s = sub.add_parser("sign")
    s.add_argument("sums")
    v = sub.add_parser("verify")
    v.add_argument("sums")
    v.add_argument("sig", nargs="?")
    a = p.parse_args(argv)
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    if a.cmd == "keygen":
        out = Path(a.out).resolve()
        if RAIZ in out.parents:
            raise SystemExit("La clave privada no puede guardarse dentro del repositorio.")
        key = Ed25519PrivateKey.generate()
        raw = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
        fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(base64.b64encode(raw).decode() + "\n")
        pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        print("Clave pública (añádela a backend/app/core/update_keys.json → keys):\n" + base64.b64encode(pub).decode())
        return 0
    sums = Path(a.sums).read_bytes()
    if a.cmd == "sign":
        sig = base64.b64encode(_priv().sign(sums)).decode()
        Path(str(a.sums) + ".sig").write_text(sig + "\n", encoding="ascii")
        print("firmado:", a.sums + ".sig")
        return 0
    from app.core.update_verify import verify_sums
    sigfile = Path(a.sig or str(a.sums) + ".sig")
    estado = verify_sums(sums, sigfile.read_text(encoding="ascii") if sigfile.exists() else None)
    print("estado:", estado)
    return 0 if estado == "verified" else 1


if __name__ == "__main__":
    raise SystemExit(main())
