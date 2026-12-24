#!/usr/bin/env python3
"""release_artifacts.py — REL-04: estado de firma y verificación automática de lo que se va a publicar.

    python scripts/release_artifacts.py status --windows signing-windows.txt --macos signing-macos.txt --out release-status.json
        Escribe release-status.json. Cada plataforma es «signed» SOLO si su archivo de estado dice exactamente `signed`;
        un archivo ausente, vacío o con otra cosa cuenta como «unsigned». Linux no se construye ni se firma: «unsigned».
    python scripts/release_artifacts.py verify release-files [--require-signature] [--pubkey BASE64]
        Comprueba la carpeta que se publica: SHA256SUMS coincide con los archivos (ni sobran ni faltan), release-status.json es válido
        y está cubierto por las sumas, hay al menos un SBOM CycloneDX legible con componentes y, si hay SHA256SUMS.sig, que verifica con
        las claves públicas de la aplicación (--pubkey sustituye a update_keys.json: solo para pruebas). Con --require-signature la falta
        de firma también es un fallo. Sale con 1 si algo falla; imprime cada motivo.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "backend"))
_HEX = re.compile(r"^[0-9a-f]{64}$")
META = {"SHA256SUMS", "SHA256SUMS.sig"}


def estado_firma(ruta: str | None) -> str:
    try:
        return "signed" if ruta and Path(ruta).read_text(encoding="utf-8", errors="ignore").strip() == "signed" else "unsigned"
    except OSError:
        return "unsigned"


def construir_estado(windows: str | None, macos: str | None) -> dict:
    return {"schema": 1, "signing": {"windows": estado_firma(windows), "macos": estado_firma(macos), "linux": "unsigned"}}


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def verificar(carpeta: Path, require_signature: bool = False, keys: list[bytes] | None = None) -> list[str]:
    """Lista de problemas (vacía = todo bien)."""
    fallos: list[str] = []
    sums_f = carpeta / "SHA256SUMS"
    if not sums_f.is_file():
        return ["falta SHA256SUMS"]
    declarado: dict[str, str] = {}
    for ln in sums_f.read_text(encoding="utf-8").splitlines():
        p = ln.strip().split(None, 1)
        if len(p) != 2 or not _HEX.match(p[0].lower()):
            fallos.append(f"línea de SHA256SUMS no válida: «{ln[:60]}»")
            continue
        declarado[p[1].lstrip("*").strip()] = p[0].lower()
    reales = {f.name for f in carpeta.iterdir() if f.is_file() and f.name not in META}
    for n, h in declarado.items():
        f = carpeta / n
        if not f.is_file():
            fallos.append(f"SHA256SUMS lista «{n}» y no está en la carpeta")
        elif _sha(f) != h:
            fallos.append(f"el hash de «{n}» no coincide con SHA256SUMS")
    for n in sorted(reales - set(declarado)):
        fallos.append(f"«{n}» se publicaría sin hash en SHA256SUMS")
    st = carpeta / "release-status.json"
    if not st.is_file():
        fallos.append("falta release-status.json")
    else:
        try:
            s = json.loads(st.read_text(encoding="utf-8")).get("signing", {})
            if not isinstance(s, dict) or any(v not in ("signed", "unsigned") for v in s.values()) or not {"windows", "macos"} <= set(s):
                fallos.append("release-status.json: «signing» debe tener windows y macos con signed/unsigned")
        except (ValueError, AttributeError):
            fallos.append("release-status.json no es JSON válido")
    sboms = sorted(carpeta.glob("*.cdx.json"))
    if not sboms:
        fallos.append("no hay ningún SBOM (*.cdx.json)")
    for b in sboms:
        try:
            d = json.loads(b.read_text(encoding="utf-8"))
            if d.get("bomFormat") != "CycloneDX" or not d.get("components"):
                fallos.append(f"SBOM {b.name}: no es CycloneDX o no tiene componentes")
        except ValueError:
            fallos.append(f"SBOM {b.name}: JSON no válido")
    sig = carpeta / "SHA256SUMS.sig"
    if sig.is_file():
        from app.core.update_verify import verify_sums
        e = verify_sums(sums_f.read_bytes(), sig.read_text(encoding="ascii", errors="ignore"), keys)
        if e != "verified":
            fallos.append(f"la firma de SHA256SUMS no verifica ({e})")
    elif require_signature:
        fallos.append("falta SHA256SUMS.sig y se exige firma")
    return fallos


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("status")
    s.add_argument("--windows")
    s.add_argument("--macos")
    s.add_argument("--out", required=True)
    v = sub.add_parser("verify")
    v.add_argument("carpeta")
    v.add_argument("--require-signature", action="store_true")
    v.add_argument("--pubkey")
    a = p.parse_args(argv)
    if a.cmd == "status":
        Path(a.out).write_text(json.dumps(construir_estado(a.windows, a.macos), indent=1) + "\n", encoding="utf-8")
        print("escrito", a.out)
        return 0
    import base64
    keys = [base64.b64decode(a.pubkey, validate=True)] if a.pubkey else None
    fallos = verificar(Path(a.carpeta), a.require_signature, keys)
    for f in fallos:
        print("✗ " + f)
    print("release: " + ("verificada" if not fallos else f"{len(fallos)} problema(s)"))
    return 1 if fallos else 0


if __name__ == "__main__":
    raise SystemExit(main())
