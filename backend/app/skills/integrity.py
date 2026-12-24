"""skills/integrity.py — integridad y firma de skills y paquetes (NEW-40 + NEW-60) sobre el manifiesto de paquetes.

No hay un formato nuevo: se usa el mismo `andromeda-plugin.json` de `packages.py` (name, version, description, author, license,
requires, permissions{sandbox, network, domains, tools}, components) y se le añaden dos bloques opcionales:

  "integrity": {"files": {"ruta": "sha256", ...}}                               ← todos los archivos salvo el propio manifiesto
  "signature": {"alg": "ed25519", "publisher", "key_id", "value"}               ← NEW-60 (opcional)

Una skill suelta exportada (NEW-40) lleva ese mismo archivo en su raíz con `kind: "skill"`, `components.skills: ["."]` y además
lo que la skill PIDE (solo informa; lo que se aplica sale de su SKILL.md, que va dentro de `integrity.files`):
  "invocation", "execution", "network_rules": [{host, methods}], "network_data", "secrets": [NOMBRES], "requires.dependencies".

La firma cubre el JSON canónico del manifiesto SIN el bloque `signature` (permisos incluidos). Estados de `verify`:

  verified        firma válida con una clave de confianza vigente y todos los archivos coinciden
  integrity_only  manifiesto con `integrity` sin firma y los archivos coinciden (integridad, NO autoría)
  unsigned        no hay manifiesto o no trae bloque `integrity`
  untrusted       firmado con una clave que no está en el almacén de confianza
  expired         la firma verifica pero la clave caducó (se trata como sin autoría: aviso, no bloqueo)
  revoked         la clave fue revocada → NO se instala
  invalid         la firma no verifica o algún archivo falta, sobra o cambió → NO se instala

Una firma prueba PROCEDENCIA, no seguridad: no concede permisos ni salta la revisión, el escáner ni los gates de siempre.
Un paquete nunca lleva credenciales: `secrets` son nombres que el usuario rellena en su llavero.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import threading
import time
from pathlib import Path

MANIFEST_FILE = "andromeda-plugin.json"                   # = packages.MANIFEST (mismo formato para paquetes y skills sueltas)
FORMAT = "andromeda-integrity/1"
BLOCK = frozenset({"revoked", "invalid"})                  # estados que impiden instalar
_KEY_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_SECRET_NAME = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
_lock = threading.RLock()


def canonical(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def folder_hashes(folder: Path) -> dict[str, str]:
    from app.skills.spec import list_files
    folder = Path(folder)
    return {rel: sha256((folder / rel).read_bytes()) for rel in list_files(folder) if rel != MANIFEST_FILE}


def _split(v) -> list[str]:
    return [x.strip() for x in re.split(r"[,;\s]+", str(v or "")) if x.strip()]


def build_skill_manifest(sk, files: dict[str, str]) -> dict:
    """Manifiesto portable (formato de `andromeda-plugin.json`) de una skill instalada (NEW-40). No incluye NINGÚN valor secreto."""
    from app.skills import policy
    meta = getattr(sk, "metadata", None) or {}
    secrets = [s for s in _split(meta.get("andromeda-secrets")) if _SECRET_NAME.match(s)]
    reglas = policy.network(sk)
    version = str(meta.get("version") or meta.get("andromeda-version") or "0.0.0")
    return {"name": sk.id, "version": version if re.match(r"^\d+\.\d+\.\d+", version) else "0.0.0",
            "description": sk.description, "license": getattr(sk, "license", "") or "", "author": str(meta.get("author") or ""),
            "kind": "skill", "components": {"skills": ["."]},
            "requires": {"dependencies": _split(meta.get("andromeda-requires"))},
            "permissions": {"sandbox": "workspace", "network": "allowlist" if reglas else "off",
                            "domains": sorted(d["host"] for d in reglas or []),
                            "tools": sorted(str(t) for t in (getattr(sk, "allowed_tools", None) or []))},
            "invocation": policy.invocation(sk), "execution": policy.execution(sk), "network_rules": reglas or [],
            "network_data": str(meta.get("andromeda-network-data", ""))[:300], "secrets": secrets,
            "integrity": {"format": FORMAT, "files": dict(sorted(files.items()))}}


def unsigned_payload(manifest: dict) -> bytes:
    return canonical({k: v for k, v in manifest.items() if k != "signature"})


def sign(manifest: dict, private_key_raw: bytes, *, publisher: str, key_id: str) -> dict:
    """Firma el manifiesto con una clave privada Ed25519 (32 bytes). Lo usa quien PUBLICA (scripts/sign_skill.py), no la app."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    if not _KEY_ID.match(key_id or ""):
        raise ValueError("key_id no válido")
    m = {k: v for k, v in manifest.items() if k != "signature"}
    sig = Ed25519PrivateKey.from_private_bytes(private_key_raw).sign(canonical(m))
    m["signature"] = {"alg": "ed25519", "publisher": str(publisher)[:120], "key_id": key_id,
                      "value": base64.b64encode(sig).decode("ascii")}
    return m


def secret_findings(texts: dict[str, str]) -> list[dict]:
    """Archivos con lo que parece un secreto real (clave, token, contraseña): no se exportan (un paquete no lleva credenciales)."""
    from app.security import redact
    out = []
    for rel, txt in texts.items():
        for f in redact.find(txt, rel):
            out.append({"file": rel, "kind": f.kind, "preview": f.preview})
    return out


# ── almacén de claves de confianza ───────────────────────────────────────────────────────────────────────────────
class TrustStore:
    """`trusted_publishers.json`: {key_id: {publisher, public_key, added_at, expires_at|None, revoked_at|None, reason}}.
    Solo el usuario añade o revoca claves (rutas con token); una clave revocada no vuelve a ser válida al re-añadirla con el mismo id."""

    def __init__(self, data_dir: Path | str | None):
        self.file = Path(data_dir) / "trusted_publishers.json" if data_dir is not None else None

    def _load(self) -> dict:
        if self.file is None:
            return {}
        try:
            d = json.loads(self.file.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, d: dict) -> None:
        from app.platform_support.fsutil import atomic_write_json
        self.file.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.file, d, ensure_ascii=False, indent=1, sort_keys=True)

    def list(self) -> list[dict]:
        now = time.time()
        return [{"key_id": k, **v, "status": self._status(v, now)} for k, v in sorted(self._load().items())]

    @staticmethod
    def _status(v: dict, now: float) -> str:
        if v.get("revoked_at"):
            return "revoked"
        if v.get("expires_at") and float(v["expires_at"]) < now:
            return "expired"
        return "ok"

    def add(self, key_id: str, publisher: str, public_key_b64: str, *, expires_at: float | None = None) -> dict:
        if self.file is None:
            raise ValueError("no hay carpeta de datos")
        if not _KEY_ID.match(str(key_id or "")):
            raise ValueError("key_id no válido (letras, números, . _ -; máx. 64)")
        try:
            raw = base64.b64decode(str(public_key_b64).strip(), validate=True)
        except ValueError:
            raise ValueError("clave pública: base64 no válido") from None
        if len(raw) != 32:
            raise ValueError("clave pública Ed25519: deben ser 32 bytes")
        with _lock:
            d = self._load()
            cur = d.get(key_id)
            if cur and cur.get("revoked_at"):
                raise ValueError("esa clave fue revocada: usa otro key_id")
            if cur and cur.get("public_key") != base64.b64encode(raw).decode():
                raise ValueError("ya hay otra clave con ese key_id")
            d[key_id] = {"publisher": str(publisher or "")[:120], "public_key": base64.b64encode(raw).decode(),
                         "added_at": time.time(), "expires_at": float(expires_at) if expires_at else None, "revoked_at": None, "reason": ""}
            self._save(d)
            return {"key_id": key_id, **d[key_id]}

    def revoke(self, key_id: str, reason: str = "") -> dict:
        with _lock:
            d = self._load()
            if key_id not in d:
                raise KeyError(key_id)
            d[key_id]["revoked_at"] = d[key_id].get("revoked_at") or time.time()
            d[key_id]["reason"] = str(reason or "")[:200]
            self._save(d)
            return {"key_id": key_id, **d[key_id]}

    def lookup(self, key_id: str) -> tuple[str, dict | None]:
        v = self._load().get(str(key_id or ""))
        if v is None:
            return "unknown", None
        return self._status(v, time.time()), v


# ── verificación ─────────────────────────────────────────────────────────────────────────────────────────────────
def verify(manifest: dict | None, actual: dict[str, str], trust: TrustStore | None, *, name: str | None = None) -> dict:
    """Estado de integridad y firma. `actual` = {ruta: sha256} de lo que de verdad se va a instalar (sin el manifiesto).
    `name`: nombre real de la skill o paquete; un manifiesto (firmado o no) de OTRO nombre no se acepta."""
    sig = (manifest or {}).get("signature")
    if manifest is None or ("integrity" not in manifest and not sig):
        return {"status": "unsigned", "problems": [], "publisher": None, "key_id": None}
    problems = []
    integ = manifest.get("integrity")
    if not isinstance(integ, dict) or not isinstance(integ.get("files"), dict):
        return {"status": "invalid", "problems": ["manifiesto sin bloque integrity.files válido"], "publisher": None, "key_id": None}
    decl = integ["files"]
    if name and manifest.get("name") and str(manifest["name"]) != str(name):
        problems.append(f"el manifiesto es de «{str(manifest['name'])[:64]}», no de «{name}»")
    for rel in sorted(set(decl) | set(actual)):
        if rel not in actual:
            problems.append(f"falta {rel}")
        elif rel not in decl:
            problems.append(f"archivo no declarado: {rel}")
        elif decl[rel] != actual[rel]:
            problems.append(f"modificado: {rel}")
    if not isinstance(sig, (dict, type(None))):
        return {"status": "invalid", "problems": ["bloque signature no válido"], "publisher": None, "key_id": None}
    pub, kid = (sig or {}).get("publisher"), (sig or {}).get("key_id")
    if problems:
        return {"status": "invalid", "problems": problems, "publisher": pub, "key_id": kid}
    if not sig:
        return {"status": "integrity_only", "problems": [], "publisher": None, "key_id": None}
    if sig.get("alg") != "ed25519":
        return {"status": "invalid", "problems": ["algoritmo de firma no admitido"], "publisher": pub, "key_id": kid}
    estado, clave = (trust.lookup(kid) if trust is not None else ("unknown", None))
    if estado == "unknown":
        return {"status": "untrusted", "problems": ["clave del publicante no está entre las de confianza"], "publisher": pub, "key_id": kid}
    if estado == "revoked":
        return {"status": "revoked", "problems": [f"clave revocada: {clave.get('reason') or 'sin motivo'}"], "publisher": pub, "key_id": kid}
    from app.security.update_verify import verify_ed25519
    if not verify_ed25519(unsigned_payload(manifest), sig.get("value"), base64.b64decode(clave["public_key"])):
        return {"status": "invalid", "problems": ["la firma no verifica"], "publisher": pub, "key_id": kid}
    if estado == "expired":
        return {"status": "expired", "problems": ["la clave del publicante caducó"], "publisher": pub, "key_id": kid}
    return {"status": "verified", "problems": [], "publisher": clave.get("publisher") or pub, "key_id": kid}


def read_manifest_from_zip(data: bytes, root: str) -> tuple[dict | None, str | None]:
    """(manifiesto | None, error). Un manifiesto ilegible es un error (no se trata como «sin firma»)."""
    import io
    import zipfile
    z = zipfile.ZipFile(io.BytesIO(data))
    try:
        raw = z.read(f"{root}/{MANIFEST_FILE}")
    except KeyError:
        return None, None
    try:
        d = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None, f"{MANIFEST_FILE} no es JSON válido"
    return (d, None) if isinstance(d, dict) else (None, f"{MANIFEST_FILE} debe ser un objeto")


def read_manifest_from_folder(folder: Path) -> tuple[dict | None, str | None]:
    p = Path(folder) / MANIFEST_FILE
    if not p.is_file():
        return None, None
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, f"{MANIFEST_FILE} no es JSON válido"
    return (d, None) if isinstance(d, dict) else (None, f"{MANIFEST_FILE} debe ser un objeto")
