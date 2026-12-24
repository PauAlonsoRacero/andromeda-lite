#!/usr/bin/env python3
"""NEW-60 — firma de una skill o paquete (herramienta de quien PUBLICA; la aplicación nunca firma).

    python scripts/sign_skill.py sign <carpeta> --key-id mi-clave --publisher "Mi nombre"
        Recalcula `integrity.files` de <carpeta>/andromeda-plugin.json (lo crea si es una skill suelta) y lo firma con Ed25519.
        La clave privada se lee SOLO de la variable ANDROMEDA_SKILL_SIGNING_KEY (base64 de 32 bytes); nunca de un archivo del repo.
    python scripts/sign_skill.py verify <carpeta>
        Comprueba integridad (sin almacén de confianza: «untrusted» = firmada y archivos intactos).
Para generar el par de claves vale `scripts/sign_release.py keygen --out <fuera del repo>`. La clave pública (base64) se reparte
aparte y cada persona la añade en Skills → Claves de publicantes de confianza.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))


def main(argv=None) -> int:
    from app.skills import integrity
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sign")
    s.add_argument("folder")
    s.add_argument("--key-id", required=True)
    s.add_argument("--publisher", required=True)
    v = sub.add_parser("verify")
    v.add_argument("folder")
    a = p.parse_args(argv)
    folder = Path(a.folder)
    man, err = integrity.read_manifest_from_folder(folder)
    if err:
        raise SystemExit(err)
    hashes = integrity.folder_hashes(folder)
    if a.cmd == "verify":
        r = integrity.verify(man, hashes, None)
        print(json.dumps(r, ensure_ascii=False))
        return 0 if r["status"] in ("integrity_only", "untrusted") else 1
    raw = os.environ.get("ANDROMEDA_SKILL_SIGNING_KEY", "").strip()
    if not raw:
        raise SystemExit("Falta ANDROMEDA_SKILL_SIGNING_KEY: no se firma ni se simula.")
    if man is None:
        if not (folder / "SKILL.md").is_file():
            raise SystemExit(f"{folder} no tiene {integrity.MANIFEST_FILE} ni SKILL.md")
        from app.skills.loader import SkillRegistry
        sk = SkillRegistry(folder.parent).get(folder.name)
        if sk is None:
            raise SystemExit("la skill no carga: corrígela antes de firmar")
        man = integrity.build_skill_manifest(sk, hashes)
    man["integrity"] = {"format": integrity.FORMAT, "files": dict(sorted(hashes.items()))}
    firmado = integrity.sign(man, base64.b64decode(raw, validate=True), publisher=a.publisher, key_id=a.key_id)
    (folder / integrity.MANIFEST_FILE).write_text(json.dumps(firmado, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    print(f"firmado {folder / integrity.MANIFEST_FILE} ({len(hashes)} archivos, clave {a.key_id})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
