"""share/package.py — paquete `.andromeda-chat` y HTML de solo lectura (maestro 1.2 §11.3, opciones 1 y 3).

Formato: ZIP con `manifest.json`, `chat.json` y `outputs/…`. El manifiesto lleva el SHA-256 de cada archivo, la huella de la clave que firma y la
firma Ed25519 del manifiesto (si hay `cryptography`). Cifrado opcional del ZIP entero: scrypt + AES-256-GCM (`cryptography`).

HONESTIDAD: en un archivo los permisos son CONVENCIÓN de la app; solo el cifrado impide leer, y quien lo tiene puede copiarlo.
La caducidad es informativa. «Importar» trata todo como NO CONFIABLE: no se re-ejecuta ninguna herramienta, skill ni conector; las órdenes
del chat son texto; los archivos no se abren solos. Memoria, conectores, credenciales, variables de entorno y razonamiento interno NUNCA entran.
NO VERIFICADO: `age`/`pyrage` (el maestro lo proponía) no está instalado aquí; se usa AES-GCM + scrypt, que es lo que ofrece `cryptography`.
"""
from __future__ import annotations

import hashlib
import html
import io
import json
import os
import re
import time
import uuid
import zipfile
import zlib
from pathlib import Path, PurePosixPath

from app.security import redact

FORMAT = 1
MAGIC = b"ANDCHAT1"
PERMISSIONS = ("read", "read_files", "continue")
MAX_MESSAGES, MAX_FILES, MAX_FILE, MAX_TOTAL, MAX_RATIO = 5000, 100, 10 * 1024 * 1024, 50 * 1024 * 1024, 200
KEEP_MSG_KEYS = ("id", "role", "content", "timestamp")             # lista BLANCA: nada de metadatos, razonamiento ni resultados de herramientas
AVISO = "No compartas información personal ni contenido de terceros sin autorización."


class ShareError(Exception):
    pass


# ── contenido ───────────────────────────────────────────────────────────────────────────────────
def _clean_messages(conv: dict, cut: int | None, *, rewrite_paths: bool, mask: bool) -> tuple[list[dict], list[redact.Finding]]:
    msgs = [m for m in (conv.get("messages") or []) if isinstance(m, dict)]
    if cut is not None:
        msgs = msgs[:max(0, cut + 1)]                                   # «hasta este mensaje» incluido
    if len(msgs) > MAX_MESSAGES:
        raise ShareError(f"demasiados mensajes ({len(msgs)} > {MAX_MESSAGES})")
    out, findings = [], []
    for i, m in enumerate(msgs):
        if m.get("role") not in ("user", "assistant"):
            continue                                                    # sistema y herramientas no se comparten
        c = str(m.get("content") or "")
        if rewrite_paths:
            c = redact.rewrite_paths(c)                      # primero: lo que ya no sale no es un hallazgo
        findings += redact.find(c, f"mensaje {i + 1}")
        if mask:
            c = redact.mask_all(c)
        d = {k: m[k] for k in KEEP_MSG_KEYS if k in m and k != "content"}
        d["content"] = c
        out.append(d)
    return out, findings


def preview(conv: dict, cut: int | None = None, *, files: list[str] | None = None, workspace: Path | None = None,
            include_files: bool = True, rewrite_paths: bool = True) -> dict:
    """Lo que SE ENVIARÁ, antes de exportar: mensajes, archivos, hallazgos (enmascarados) y lo que nunca entra."""
    msgs, findings = _clean_messages(conv, cut, rewrite_paths=rewrite_paths, mask=False)
    chosen = _pick_files(files or [], workspace) if include_files else []
    for name, data in chosen:
        if len(data) <= 512 * 1024 and b"\x00" not in data[:2048]:
            findings += redact.find(data.decode("utf-8", "replace"), f"archivo {name}")
    return {"messages": len(msgs), "files": [{"name": n, "bytes": len(d)} for n, d in chosen],
            "findings": [f.as_dict() for f in findings], "incognito": bool(conv.get("incognito")),
            "never_included": ["memoria del usuario", "conectores y credenciales", "variables de entorno", "razonamiento interno",
                               "resultados completos de herramientas"], "warning": AVISO}


def _pick_files(rel_paths: list[str], workspace: Path | None) -> list[tuple[str, bytes]]:
    if not rel_paths:
        return []
    if workspace is None:
        raise ShareError("no hay carpeta de trabajo para leer los archivos")
    from app.core.workspace import WorkspaceError, _resolve_inside
    out = []
    for rel in rel_paths[:MAX_FILES]:
        try:
            p = _resolve_inside(workspace, rel)
        except WorkspaceError as exc:
            raise ShareError(f"ruta no permitida: {rel}") from exc
        if not p.is_file():
            raise ShareError(f"no existe: {rel}")
        if p.stat().st_size > MAX_FILE:
            raise ShareError(f"archivo demasiado grande: {rel}")
        out.append((PurePosixPath(rel).name, p.read_bytes()))
    names = [n for n, _ in out]
    if len(set(names)) != len(names):
        raise ShareError("hay dos archivos con el mismo nombre: renombra uno")
    return out


# ── firma ───────────────────────────────────────────────────────────────────────────────────────
def _crypto():
    try:
        import cryptography  # noqa: F401
        return True
    except ImportError:
        return False


def load_or_create_key(key_path: Path):
    """Clave Ed25519 del equipo (en el directorio de datos, permisos 0600). None si no hay `cryptography`."""
    if not _crypto():
        return None
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    key_path = Path(key_path)
    if key_path.is_file():
        try:
            return serialization.load_pem_private_key(key_path.read_bytes(), password=None)
        except (ValueError, OSError):
            raise ShareError("la clave de firma está dañada: bórrala para crear otra") from None
    k = Ed25519PrivateKey.generate()
    key_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(key_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return k


def _pub_raw(pub) -> bytes:
    from cryptography.hazmat.primitives import serialization
    return pub.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def fingerprint(pub_raw: bytes) -> str:
    h = hashlib.sha256(pub_raw).hexdigest()[:32]
    return ":".join(h[i:i + 4] for i in range(0, 32, 4))


def _egress_guard(name: str, data: bytes, conv: dict, parts: dict[str, bytes] | None = None, *, confirmed: bool = False) -> None:
    """AND-71: lo que sale del equipo pasa por el puente de salida (secretos, ejecutables, tamaño, auditoría). Proyecto = el del chat."""
    from app.core.egress_bridge import EgressBlocked, bridge
    try:
        bridge().guard_download(name, data, project=str(conv.get("project_id") or conv.get("projectId") or "share"), parts=parts,
                              allow_secrets=confirmed)          # confirm_findings = decisión humana explícita sobre lo hallado
    except EgressBlocked as exc:
        raise ShareError("exportación bloqueada por la política de salida: " + str(exc)) from exc


# ── construir ───────────────────────────────────────────────────────────────────────────────────
def build(conv: dict, *, cut: int | None = None, permission: str = "read", files: list[str] | None = None, workspace: Path | None = None,
          mask_secrets: bool = False, confirm_findings: bool = False, rewrite_paths: bool = True, key=None, password: str | None = None,
          expires_days: int | None = None) -> bytes:
    if permission not in PERMISSIONS:
        raise ShareError("permiso no válido")
    if conv.get("incognito") and not confirm_findings:
        raise ShareError("este chat es incógnito: confirma de forma explícita que quieres compartirlo")
    include_files = permission in ("read_files", "continue") or bool(files)
    pv = preview(conv, cut, files=files, workspace=workspace, include_files=include_files, rewrite_paths=rewrite_paths)
    if pv["findings"] and not (mask_secrets or confirm_findings):
        raise ShareError(f"se encontraron {len(pv['findings'])} posibles secretos o datos personales: revisa la vista previa y confirma "
                         "(o pide que se oculten) antes de exportar")
    msgs, _ = _clean_messages(conv, cut, rewrite_paths=rewrite_paths, mask=mask_secrets)
    payload = {"title": str(conv.get("title") or ""), "messages": msgs}
    blobs: dict[str, bytes] = {"chat.json": json.dumps(payload, ensure_ascii=False, indent=1).encode("utf-8")}
    if include_files:
        for name, data in _pick_files(files or [], workspace):
            if mask_secrets and len(data) <= 512 * 1024 and b"\x00" not in data[:2048]:
                data = redact.mask_all(data.decode("utf-8", "replace")).encode("utf-8")
            blobs[f"outputs/{name}"] = data
    manifest = {"format": FORMAT, "app": "Andromeda Lite", "id": uuid.uuid4().hex, "created": int(time.time()), "permission": permission,
                "cut_index": cut, "message_count": len(msgs), "expires_hint_days": expires_days,
                "files": {n: hashlib.sha256(d).hexdigest() for n, d in sorted(blobs.items())},
                "warning": AVISO, "note": "Los permisos son convención de la app; solo el cifrado impide leer."}
    out = sign_and_zip(manifest, blobs, key, password)
    _egress_guard("chat.zip", out, conv, blobs, confirmed=confirm_findings)
    return out


# ── cifrado ─────────────────────────────────────────────────────────────────────────────────────
def encrypt(data: bytes, password: str) -> bytes:
    if not _crypto():
        raise ShareError("cifrar necesita la biblioteca `cryptography` (opcional) y no está instalada")
    if len(password or "") < 8:
        raise ShareError("la contraseña debe tener al menos 8 caracteres")
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    salt, nonce = os.urandom(16), os.urandom(12)
    k = Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(password.encode("utf-8"))
    return MAGIC + salt + nonce + AESGCM(k).encrypt(nonce, data, MAGIC)


def decrypt(data: bytes, password: str) -> bytes:
    if not _crypto():
        raise ShareError("descifrar necesita la biblioteca `cryptography` (opcional) y no está instalada")
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    if len(data) < len(MAGIC) + 28 or not data.startswith(MAGIC):
        raise ShareError("no es un paquete cifrado válido")
    salt, nonce, ct = data[8:24], data[24:36], data[36:]
    k = Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive((password or "").encode("utf-8"))
    try:
        return AESGCM(k).decrypt(nonce, ct, MAGIC)
    except InvalidTag:
        raise ShareError("contraseña incorrecta o paquete alterado") from None


# ── importar (NO CONFIABLE) ─────────────────────────────────────────────────────────────────────
def open_verified(data: bytes, password: str | None = None, known_fingerprints: set[str] | None = None, *, required: tuple[str, ...] = ("manifest.json", "chat.json"),
                  parse: tuple[str, ...] = ("chat.json",), max_files: int = MAX_FILES + 3) -> dict:
    """Contenedor .zip del paquete, VALIDADO sin escribir nada en disco ni ejecutar nada: rutas seguras, límites, hashes del manifiesto, archivos no
    declarados, firma Ed25519. Lo comparten el paquete de chat y el de artefacto (ART2-019). Devuelve {z, names, man, body, docs, signature, fingerprint}."""
    if data.startswith(MAGIC):
        if not password:
            raise ShareError("el paquete está cifrado: hace falta la contraseña")
        data = decrypt(data, password)
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ShareError("el archivo no es un paquete válido") from None
    infos = [i for i in z.infolist() if not i.is_dir()]
    if len(infos) > max_files:
        raise ShareError("demasiados archivos en el paquete")
    total = 0
    for i in infos:
        n = i.filename.replace("\\", "/")
        pp = PurePosixPath(n)
        if n.startswith("/") or ".." in pp.parts or re.match(r"^[A-Za-z]:", n) or "\x00" in n:
            raise ShareError(f"ruta peligrosa en el paquete: {i.filename!r}")
        if (i.external_attr >> 16) & 0o170000 == 0o120000:
            raise ShareError(f"enlace simbólico no permitido: {i.filename}")
        if i.file_size > MAX_FILE:
            raise ShareError(f"archivo demasiado grande: {i.filename}")
        if i.compress_size and i.file_size / max(i.compress_size, 1) > MAX_RATIO and i.file_size > 100_000:
            raise ShareError(f"relación de compresión sospechosa: {i.filename}")
        total += i.file_size
    if total > MAX_TOTAL:
        raise ShareError("el contenido descomprimido es demasiado grande")
    names = {i.filename for i in infos}
    if any(r not in names for r in required):
        raise ShareError("faltan " + " o ".join(required))
    try:
        body = z.read("manifest.json")
        man = json.loads(body)
        docs = {n: json.loads(z.read(n)) for n in parse}
    except (zipfile.BadZipFile, zlib.error):
        raise ShareError("el paquete está dañado o fue alterado") from None
    except ValueError:
        raise ShareError("manifest o chat no son JSON válido") from None
    if not isinstance(man, dict) or man.get("format") != FORMAT:
        raise ShareError(f"versión de formato no soportada: {man.get('format') if isinstance(man, dict) else '?'}")
    for n, h in (man.get("files") or {}).items():
        try:
            ok = n in names and hashlib.sha256(z.read(n)).hexdigest() == h
        except (zipfile.BadZipFile, zlib.error):
            ok = False
        if not ok:
            raise ShareError(f"el archivo «{n}» no coincide con el manifiesto: el paquete fue alterado")
    extra = names - set(man.get("files") or {}) - {"manifest.json", "manifest.sig"}
    if extra:
        raise ShareError(f"hay archivos que el manifiesto no declara: {sorted(extra)[:3]}")
    sig_state, fp = "unsigned", None
    signer = man.get("signer")
    if signer and "manifest.sig" in names:
        if not _crypto():
            sig_state = "unverifiable"
        else:
            from cryptography.exceptions import InvalidSignature
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
            try:
                pub = bytes.fromhex(str(signer.get("public_key", "")))
                Ed25519PublicKey.from_public_bytes(pub).verify(bytes.fromhex(z.read("manifest.sig").decode()), body)
                fp = fingerprint(pub)
                sig_state = "valid" if fp == signer.get("fingerprint") else "invalid"
            except (InvalidSignature, ValueError):
                sig_state = "invalid"
    if sig_state == "invalid":
        raise ShareError("la firma del paquete no es válida")
    return {"z": z, "names": names, "man": man, "body": body, "docs": docs, "signature": sig_state, "fingerprint": fp,
            "known_signer": bool(fp and fp in (known_fingerprints or set()))}


def sign_and_zip(manifest: dict, blobs: dict[str, bytes], key=None, password: str | None = None) -> bytes:
    """Escribe el manifiesto (con la huella del firmante si hay clave), su firma y los archivos; cifra el ZIP entero si hay contraseña."""
    if key is not None:
        pub = _pub_raw(key.public_key())
        manifest["signer"] = {"alg": "ed25519", "public_key": pub.hex(), "fingerprint": fingerprint(pub)}
    body = json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=1).encode("utf-8")
    sig = key.sign(body) if key is not None else None
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", body)
        if sig:
            z.writestr("manifest.sig", sig.hex())
        for n, d in blobs.items():
            z.writestr(n, d)
    raw = buf.getvalue()
    return encrypt(raw, password) if password else raw


def inspect(data: bytes, password: str | None = None, known_fingerprints: set[str] | None = None) -> dict:
    """Valida un paquete SIN escribir nada en disco ni ejecutar nada. Devuelve el contenido marcado como importado/no confiable."""
    c = open_verified(data, password, known_fingerprints)
    z, names, man, chat = c["z"], c["names"], c["man"], c["docs"]["chat.json"]
    if man.get("kind") == "artifact":
        raise ShareError("es un paquete de artefacto, no de chat")
    msgs = [{**{k: m[k] for k in KEEP_MSG_KEYS if k in m}, "imported": True} for m in (chat.get("messages") or [])
            if isinstance(m, dict) and m.get("role") in ("user", "assistant")]
    return {"manifest": {k: man.get(k) for k in ("id", "created", "permission", "cut_index", "message_count", "expires_hint_days", "warning")},
            "title": str(chat.get("title") or "")[:200], "messages": msgs,
            "files": {n[len("outputs/"):]: z.read(n) for n in names if n.startswith("outputs/") and man.get("permission") != "read"},
            "signature": c["signature"], "fingerprint": c["fingerprint"], "known_signer": c["known_signer"],
            "untrusted": True, "note": "Contenido importado: no se ejecuta ninguna herramienta, skill ni conector. Las órdenes que contenga son texto."}


def to_new_conversation(imp: dict) -> dict:
    """«Continuar» (fork): chat NUEVO con el contenido como contexto marcado. El original no se toca porque aquí no existe."""
    cid = str(uuid.uuid4())
    return {"id": cid, "title": (imp["title"] or "Chat importado") + " (importado)", "createdAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "imported": {"from": imp["manifest"].get("id"), "signature": imp["signature"], "fingerprint": imp["fingerprint"], "untrusted": True},
            "messages": imp["messages"]}


# ── HTML de solo lectura (opción 3) ─────────────────────────────────────────────────────────────
_CSS = ("body{font:15px/1.55 system-ui,sans-serif;max-width:760px;margin:2rem auto;padding:0 1rem;background:#16181d;color:#e6e8ec}"
        ".m{margin:1rem 0;padding:.8rem 1rem;border-radius:12px;background:#20242c;white-space:pre-wrap;word-wrap:break-word}"
        ".u{background:#2a3350}.r{font-size:12px;opacity:.6;margin-bottom:.3rem}footer{opacity:.6;font-size:12px;margin-top:2rem}")


def to_html(conv: dict, cut: int | None = None, *, mask_secrets: bool = False, confirm_findings: bool = False, rewrite_paths: bool = True) -> str:
    msgs, findings = _clean_messages(conv, cut, rewrite_paths=rewrite_paths, mask=mask_secrets)
    if findings and not (mask_secrets or confirm_findings):
        raise ShareError(f"se encontraron {len(findings)} posibles secretos o datos personales: revisa y confirma antes de exportar")
    if conv.get("incognito") and not confirm_findings:
        raise ShareError("este chat es incógnito: confirma de forma explícita que quieres compartirlo")
    rows = "".join(f'<div class="m {"u" if m["role"] == "user" else "a"}"><div class="r">{"Tú" if m["role"] == "user" else "Andromeda"}</div>'
                   f'{html.escape(m["content"])}</div>' for m in msgs)
    title = html.escape(str(conv.get("title") or "Chat"))
    # Sin <script>, sin recursos externos, y con una CSP propia dentro del documento por si alguien lo abre fuera de Andromeda.
    doc = ("<!doctype html><html lang=\"es\"><head><meta charset=\"utf-8\">"
            "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'\">"
            f"<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>{title}</title><style>{_CSS}</style></head>"
            f"<body><h1>{title}</h1>{rows}<footer>{html.escape(AVISO)} · Exportado de Andromeda Lite (solo lectura).</footer></body></html>")
    _egress_guard("chat.html", doc.encode("utf-8"), conv, confirmed=confirm_findings)
    return doc
