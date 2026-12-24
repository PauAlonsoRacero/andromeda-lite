"""core/install_quarantine.py — IN-04: extracción endurecida de paquetes de terceros y cuarentena inerte y visible.

· `extract_archive`: ZIP o TAR(.gz). Rechaza rutas absolutas, `..`, unidades de Windows, NUL/control, nombres reservados, enlaces
  simbólicos/duros/dispositivos, colisiones por mayúsculas/Unicode, bombas (nº de archivos, bytes, relación de compresión) y cabeceras que
  mienten sobre el tamaño. Escribe en una carpeta NUEVA con O_EXCL|O_NOFOLLOW y sin permisos de ejecución. Nunca usa `extractall`.
· Cuarentena: copia INERTE en <estado>/quarantine/<id>/ (sufijo `.inert`, 0600, fuera de cualquier ámbito que se cargue) + `meta.json`
  con los hallazgos. No se carga ni se instala; solo se lista y se descarta.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import tarfile
import time
import unicodedata
import uuid
import zipfile
from pathlib import Path, PurePosixPath

from app.platform_support.fsutil import atomic_write_json, atomic_write_bytes
from app.skills import spec

MAX_FILES, MAX_TOTAL, MAX_FILE, MAX_RATIO = spec.ZIP_MAX_FILES, spec.ZIP_MAX_TOTAL, spec.ZIP_MAX_FILE, spec.ZIP_MAX_RATIO
MAX_DEPTH, MAX_PATH = 20, 240
_RESERVED = re.compile(r"^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?$", re.I)
_QID = re.compile(r"^q-[0-9a-f]{12}$")


class ExtractError(ValueError):
    pass


def safe_member_name(raw: str) -> str:
    n = str(raw).replace("\\", "/")
    while n.startswith("./"):
        n = n[2:]
    if not n or "\x00" in n or any(ord(c) < 32 for c in n):
        raise ExtractError(f"nombre no válido en el paquete: {raw!r}")
    if n.startswith("/") or re.match(r"^[A-Za-z]:", n) or n.startswith("//"):
        raise ExtractError(f"ruta absoluta en el paquete: {raw!r}")
    parts = PurePosixPath(n).parts
    if ".." in parts or "" in n.split("/")[:-1]:
        raise ExtractError(f"recorrido de rutas en el paquete: {raw!r}")
    if len(parts) > MAX_DEPTH or len(n) > MAX_PATH:
        raise ExtractError(f"ruta demasiado profunda o larga: {raw!r}")
    for p in parts:
        if p.endswith((".", " ")) or _RESERVED.match(p) or ":" in p:
            raise ExtractError(f"nombre reservado o ambiguo en el paquete: {raw!r}")
    return "/".join(parts)


def _entries(data: bytes):
    """Rinde (nombre, tamaño_declarado, abrir()) validando cada entrada; rechaza lo que no es un archivo regular."""
    if zipfile.is_zipfile(io.BytesIO(data)):
        z = zipfile.ZipFile(io.BytesIO(data))
        for i in z.infolist():
            if i.is_dir():
                continue
            mode = (i.external_attr >> 16) & 0o170000
            if mode and mode != 0o100000:
                raise ExtractError(f"enlace o archivo especial no permitido: {i.filename}")
            if i.flag_bits & 0x1:
                raise ExtractError(f"archivo cifrado no permitido: {i.filename}")
            if i.file_size > MAX_FILE or (i.compress_size and i.file_size / max(i.compress_size, 1) > MAX_RATIO and i.file_size > 1_000_000):
                raise ExtractError(f"archivo demasiado grande o relación de compresión sospechosa: {i.filename}")
            yield i.filename, i.file_size, (lambda i=i: z.open(i))
        return
    try:
        t = tarfile.open(fileobj=io.BytesIO(data), mode="r:*")
    except tarfile.TarError as e:
        raise ExtractError("el archivo no es un .zip ni un .tar válido") from e
    for m in t:
        if m.isdir():
            continue
        if not m.isreg():
            raise ExtractError(f"enlace o archivo especial no permitido: {m.name}")
        if m.size > MAX_FILE:
            raise ExtractError(f"archivo demasiado grande: {m.name}")
        yield m.name, m.size, (lambda m=m: t.extractfile(m))


def extract_archive(data: bytes, dest_parent: Path) -> tuple[Path, list[dict]]:
    """Extrae a `dest_parent/<uuid>/`. Si algo falla se borra lo escrito y se lanza ExtractError (nada queda a medias)."""
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise ExtractError("paquete vacío")
    dest_parent = Path(dest_parent)
    dest_parent.mkdir(parents=True, exist_ok=True)
    dest = dest_parent / uuid.uuid4().hex[:12]
    dest.mkdir()
    base = dest.resolve()
    seen: dict[str, str] = {}
    files, total = [], 0
    try:
        for raw, declared, opener in _entries(bytes(data)):
            name = safe_member_name(raw)
            k = unicodedata.normalize("NFC", name).casefold()
            if k in seen:
                raise ExtractError(f"dos entradas colisionan en el mismo archivo: {raw!r} y {seen[k]!r}")
            seen[k] = raw
            if len(files) >= MAX_FILES:
                raise ExtractError("demasiados archivos en el paquete")
            target = (base / name)
            parent = target.parent
            for anc in (parent, *parent.parents):                       # ningún ancestro (hasta la base) puede ser un enlace
                if anc == base:
                    break
                if anc.is_symlink():
                    raise ExtractError(f"enlace simbólico en el camino: {raw!r}")
            parent.mkdir(parents=True, exist_ok=True)
            if base not in parent.resolve().parents and parent.resolve() != base:
                raise ExtractError(f"la ruta sale del destino: {raw!r}")
            fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
            h, n = hashlib.sha256(), 0
            with os.fdopen(fd, "wb") as out, opener() as src:
                while True:
                    chunk = src.read(65536)
                    if not chunk:
                        break
                    n += len(chunk)
                    if n > min(declared, MAX_FILE) or total + n > MAX_TOTAL:       # la cabecera mentía o es una bomba
                        raise ExtractError(f"el contenido real supera lo declarado o el límite: {raw!r}")
                    h.update(chunk)
                    out.write(chunk)
            total += n
            os.chmod(target, 0o644)                                       # nunca ejecutable
            files.append({"path": name, "size": n, "sha256": h.hexdigest()})
        if not files:
            raise ExtractError("el paquete no contiene archivos")
    except BaseException as e:
        shutil.rmtree(dest, ignore_errors=True)
        if isinstance(e, (ExtractError, KeyboardInterrupt)):
            raise
        if isinstance(e, (zipfile.BadZipFile, tarfile.TarError, OSError, EOFError, RuntimeError, ValueError)):
            raise ExtractError(f"paquete no válido o dañado: {type(e).__name__}") from e
        raise
    return dest, files


# ── cuarentena ───────────────────────────────────────────────────────────────
def _qdir(sd: Path) -> Path:
    return Path(sd) / "quarantine"


def quarantine(sd: Path, *, plan_id: str, components: list[dict], blobs: dict[str, dict[str, bytes]], reason: str) -> str:
    """`blobs`: id de componente → {ruta: bytes}. Deja el paquete inerte: sin extensión original, 0600, fuera de cualquier ámbito."""
    qid = f"q-{uuid.uuid4().hex[:12]}"
    d = _qdir(sd) / qid
    meta = {"id": qid, "plan_id": plan_id, "created_at": time.time(), "reason": reason, "inert": True, "components": [
        {k: c.get(k) for k in ("kind", "id", "source", "version", "trust", "trust_declared")} | {"scan": c.get("scan"), "files": sorted(blobs.get(c["id"], {}))}
        for c in components]}
    for cid, fs in blobs.items():
        h = hashlib.sha256(cid.encode()).hexdigest()[:10]
        for rel, data in fs.items():
            atomic_write_bytes(d / "files" / h / (hashlib.sha256(rel.encode()).hexdigest()[:16] + ".inert"), data, mode=0o600)
    atomic_write_json(d / "meta.json", meta, indent=1, sort_keys=True, default=str)
    return qid


def list_quarantine(sd: Path) -> list[dict]:
    out = []
    for m in sorted(_qdir(sd).glob("q-*/meta.json")) if _qdir(sd).is_dir() else []:
        try:
            out.append(json.loads(m.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return out


def discard(sd: Path, qid: str) -> bool:
    """Borra una cuarentena (acción de la persona). No instala nada."""
    if not _QID.match(str(qid)):
        raise ValueError("id de cuarentena no válido")
    d = _qdir(sd) / qid
    if not d.is_dir() or d.is_symlink():
        return False
    shutil.rmtree(d)
    return True
