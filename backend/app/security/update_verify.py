"""update_verify.py — REL-05: autoría de las actualizaciones.

El hash de una release que se descarga de la MISMA release no prueba quién la hizo: quien manipule los archivos manipula también las
sumas. Por eso `SHA256SUMS` va firmado con una clave Ed25519 cuya parte pública viaja DENTRO de la aplicación (`update_keys.json`); la privada
vive solo como secreto del CI (`scripts/sign_release.py`). Resultados (`status`):

  verified   firma válida con una clave de confianza → los hashes de `SHA256SUMS` sí prueban autoría.
  unsigned   la release no trae `SHA256SUMS.sig` → solo integridad frente a corrupción, NO autoría.
  invalid    hay firma y NO verifica (manipulada o de otra clave) → no se ofrecen hashes como fiables.
  unbound    la firma es válida pero no liga la release a su tag/versión (`release-status.json` firmado con `tag`):
             no se ofrece como de confianza (posible reutilización de una release vieja, rollback).
  no_key     esta versión de Andromeda no lleva claves de confianza (aún no se han generado) → no se puede comprobar.

Sin `cryptography` (opcional en algunas instalaciones) el resultado es `no_key`: nunca «verified» sin haberlo comprobado.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import unicodedata
from pathlib import Path

KEYS_FILE = Path(__file__).resolve().parents[1] / "core" / "update_keys.json"
MAX_NOTES = 2000
_HEX = re.compile(r"^[0-9a-f]{64}$")


def trusted_keys() -> list[bytes]:
    """Claves públicas Ed25519 (32 bytes, base64) que el propietario ha incluido en la aplicación."""
    try:
        raw = json.loads(KEYS_FILE.read_text(encoding="utf-8")).get("keys", [])
    except (OSError, ValueError):
        return []
    out = []
    for k in raw:
        try:
            b = base64.b64decode(str(k), validate=True)
        except (binascii.Error, ValueError):
            continue
        if len(b) == 32:
            out.append(b)
    return out


def verify_sums(sums: bytes, signature_b64: str | None, keys: list[bytes] | None = None) -> str:
    """Estado de autoría de `SHA256SUMS` (ver el docstring del módulo). No lanza: cualquier problema es un estado."""
    keys = trusted_keys() if keys is None else keys
    if not keys:
        return "no_key"
    if not signature_b64 or not signature_b64.strip():
        return "unsigned"
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError:
        return "no_key"
    try:
        sig = base64.b64decode(signature_b64.strip(), validate=True)
    except (binascii.Error, ValueError):
        return "invalid"
    for k in keys:
        try:
            Ed25519PublicKey.from_public_bytes(k).verify(sig, sums)
            return "verified"
        except (InvalidSignature, ValueError):
            continue
    return "invalid"


def _vtuple(v: str) -> tuple[int, ...]:
    out = []
    for chunk in (v or "").lstrip("vV").strip().split("."):
        num = "".join(ch for ch in chunk if ch.isdigit())
        out.append(int(num) if num else 0)
    return tuple(out) or (0,)


def bind_release(sums_text: str, status_bytes: bytes | None, latest_tag: str, current: str) -> str:
    """Anti-rollback: la firma de `SHA256SUMS` solo prueba autoría de ESOS archivos; una release vieja firmada podría
    reutilizarse bajo un tag nuevo. `release-status.json` va cubierto por las sumas firmadas y debe declarar `tag`.
    Devuelve `ok`, `unbound` (sin `release-status.json` cubierto o sin `tag`), `tag_mismatch` (el tag firmado no es el de la release
    que se ofrece) o `rollback` (versión firmada menor que la instalada)."""
    if not status_bytes or sums_hash_of(sums_text, "release-status.json") != hashlib.sha256(status_bytes).hexdigest():
        return "unbound"
    try:
        tag = str(json.loads(status_bytes).get("tag") or "")
    except (ValueError, AttributeError):
        return "unbound"
    if not tag:
        return "unbound"
    if _vtuple(tag) != _vtuple(latest_tag) or tag.lstrip("vV").strip() != (latest_tag or "").lstrip("vV").strip():
        return "tag_mismatch"
    if _vtuple(tag) < _vtuple(current):
        return "rollback"
    return "ok"


def verify_ed25519(data: bytes, signature_b64: str | None, public_key: bytes) -> bool:
    """NEW-60: firma Ed25519 de `data` con UNA clave pública concreta (32 bytes). Sin `cryptography` o con firma mal formada: False
    (nunca «válida» sin haberlo comprobado). La usa también la firma de skills y paquetes (`skills/integrity.py`)."""
    if not signature_b64 or len(public_key or b"") != 32:
        return False
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError:
        return False
    try:
        sig = base64.b64decode(str(signature_b64).strip(), validate=True)
        Ed25519PublicKey.from_public_bytes(public_key).verify(sig, data)
        return True
    except (InvalidSignature, binascii.Error, ValueError):
        return False


def sums_hash_of(sums_text: str, name: str) -> str | None:
    """Hash que `SHA256SUMS` declara para `name` (None si no está o no es un SHA-256 válido)."""
    for ln in (sums_text or "").splitlines():
        p = ln.strip().split(None, 1)
        if len(p) == 2 and p[1].lstrip("*").strip() == name and _HEX.match(p[0].lower()):
            return p[0].lower()
    return None


_TAGS = re.compile(r"<[^>\n]{0,500}>")
# SA5-03: cuantificadores POSESIVOS (Python ≥ 3.11) y topes: sin retroceso, `[a](` o `![](` repetidos ya no son N².
_IMG = re.compile(r"!\[[^\]]{0,500}+\]\([^)]{0,2000}+\)")
_LINK = re.compile(r"\[([^\]]{1,200}+)\]\(([^)\s]{1,500}+)[^)]{0,2000}+\)")
_BIDI = {chr(c) for c in (0x200B, 0x200C, 0x200D, 0x200E, 0x200F, 0x202A, 0x202B, 0x202C, 0x202D, 0x202E, 0x2060, 0x2066, 0x2067, 0x2068, 0x2069, 0xFEFF)}


def sanitize_notes(body: str | None, limit: int = MAX_NOTES) -> str:
    """Notas de la release → texto Markdown inerte: sin HTML, sin imágenes (rastreo), sin enlaces que no sean https, sin caracteres de control
    ni de dirección (que pueden disfrazar texto). Los enlaces https se muestran como «texto (url)» para que se vea adónde van."""
    s = unicodedata.normalize("NFC", str(body or ""))
    s = "".join(c for c in s if (c in "\n\t" or (unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co") and c not in _BIDI)))
    s = _IMG.sub("", s)
    s = _TAGS.sub("", s)
    s = _LINK.sub(lambda m: f"{m.group(1)} ({m.group(2)})" if m.group(2).lower().startswith("https://") else m.group(1), s)
    s = re.sub(r"(?i)\b(javascript|data|vbscript|file):[^\s)]*", "", s)
    s = re.sub(r"\n{3,}", "\n\n", s).strip()
    return s[:limit]
