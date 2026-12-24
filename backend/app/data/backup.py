"""backup.py — «Exportar todo» / «Importar» de los datos del usuario en un único .zip (F76, §4.13).

Qué entra: conversaciones, memorias (con fecha, importancia, origen y vigencia), perfil de memoria, ajustes de la
interfaz SIN claves, skills propias y archivos de proyectos. Cada archivo lleva su sha256 en `manifest.json`.

Qué NO entra (y el manifiesto lo dice, para que nadie crea que tiene una copia completa):
  · claves y tokens (llavero del sistema, mcp_secrets.json): nunca salen de este equipo;
  · el historial de versiones de archivos (§4.26) y los archivos del workspace: pueden ser enormes y viven en tu carpeta;
  · los modelos de Ollama: se vuelven a descargar.

La copia NO está cifrada. Guárdala en un disco cifrado o no la subas a la nube tal cual.

Importar es SIEMPRE una fusión: nunca borra lo que ya tienes. Antes de escribir nada se hace una vista previa
(`inspect`) que verifica los hashes y cuenta qué es nuevo y qué ya existe; antes de restaurar se guarda una copia de
seguridad de tu estado actual.
"""
from __future__ import annotations

import hashlib
import contextlib
import json
import math
import os
import re
import shutil
import tempfile
import time
import unicodedata
import zipfile
from pathlib import Path, PurePosixPath

FORMAT = 3
APP = "andromeda-lite"
MAX_TOTAL = 2 * 1024**3          # descomprimido: tope total
MAX_MEMBER = 512 * 1024**2
MAX_MEMBERS = 20_000
LIMITE_PROYECTOS = 200 * 1024**2  # no se empaquetan proyectos mayores que esto (se avisa)
_TROZO = 1024 * 1024              # CORE-09: copia y hash por trozos de 1 MiB

SECRETO = re.compile(r"(api[_-]?key|token|secret|passw|credential|authorization)", re.I)
FIJOS = {"manifest.json", "conversations.json", "memories.json", "memory_profile.json", "ui_state.json"}
DIRS = ("user_skills/", "projects/")

EXCLUIDO = [
    {"que": "claves y tokens", "por_que": "nunca salen de este equipo (llavero del sistema)."},
    {"que": "historial de versiones de archivos", "por_que": "puede ocupar gigas; sigue en esta carpeta de datos."},
    {"que": "archivos de tu workspace", "por_que": "ya están en tu carpeta; haz copia de esa carpeta aparte."},
    {"que": "modelos de Ollama", "por_que": "se descargan de nuevo con `ollama pull`."},
]


class BackupError(Exception):
    """Mensaje en lenguaje llano apto para mostrar al usuario."""


def data_dir(app) -> Path:
    return Path(getattr(app.state.settings, "memory_db_path", "data/memory.db")).parent


def backups_dir(app) -> Path:
    d = data_dir(app) / "backups"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _scrub(o):
    """Quita valores de cualquier clave que parezca un secreto, a cualquier profundidad."""
    if isinstance(o, dict):
        return {k: ("" if SECRETO.search(str(k)) and not isinstance(v, (dict, list)) else _scrub(v)) for k, v in o.items()}
    if isinstance(o, list):
        return [_scrub(x) for x in o]
    return o


def _norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", (t or "").lower())
    return re.sub(r"\W+", " ", "".join(c for c in t if not unicodedata.combining(c))).strip()


def _safe_name(n: str) -> bool:
    p = PurePosixPath(n)
    if n.startswith(("/", "\\")) or p.is_absolute() or ".." in p.parts or "\\" in n or ":" in n.split("/")[0]:
        return False
    return n in FIJOS or n.startswith(DIRS)


# ── exportar ────────────────────────────────────────────────────────────────
async def _collect(app) -> tuple[dict[str, "bytes | Path"], dict, list[str]]:
    """CORE-09: los archivos de skills y proyectos se devuelven como RUTA (se copian por trozos al escribir la copia),
    no como bytes: antes un proyecto de 200 MB se cargaba entero en memoria."""
    files: dict[str, bytes | Path] = {}
    counts: dict = {}
    avisos: list[str] = []
    base = data_dir(app)

    chats = getattr(app.state, "chat_store", None)
    convs = chats.list_conversations() if chats else []
    files["conversations.json"] = json.dumps(convs, ensure_ascii=False).encode()
    counts["conversaciones"] = len(convs)

    mem = getattr(app.state, "memory_store", None)
    memorias: list[dict] = []
    if mem is not None:
        try:
            memorias = await mem.list_all(limit=1_000_000, include_superseded=True)
        except Exception as exc:                                  # noqa: BLE001
            avisos.append(f"no se pudieron leer las memorias: {exc}")
    files["memories.json"] = json.dumps(memorias, ensure_ascii=False).encode()
    counts["memorias"] = len(memorias)

    prof = base / "memory_profile.json"
    if prof.exists():
        files["memory_profile.json"] = prof.read_bytes()
    ui = base / "ui_state.json"
    if ui.exists():
        try:
            estado = json.loads(ui.read_text(encoding="utf-8"))
            estado.pop("andromeda_conversations", None)        # ya van en conversations.json
            files["ui_state.json"] = json.dumps(_scrub(estado), ensure_ascii=False).encode()
        except Exception:                                          # noqa: BLE001
            avisos.append("ui_state.json ilegible: no se incluye")

    for carpeta, dest, tope in (("user_skills", "user_skills/", None), ("projects", "projects/", LIMITE_PROYECTOS)):
        raiz = base / carpeta
        if not raiz.is_dir():
            continue
        total, n = 0, 0
        pend: dict[str, bytes | Path] = {}
        for f in sorted(raiz.rglob("*")):
            if f.is_symlink() or not f.is_file():
                continue
            tam = f.stat().st_size
            total += tam
            if tope is not None and total > tope:
                avisos.append(f"{carpeta}: supera {tope // 2**20} MB; no se incluye (copia esa carpeta aparte)")
                pend = {}
                break
            pend[dest + f.relative_to(raiz).as_posix()] = f
            n += 1
        files.update(pend)
        counts[carpeta] = n if pend else 0
    return files, counts, avisos


def _write_member(z: zipfile.ZipFile, name: str, src: "bytes | Path") -> dict:
    """Escribe un miembro por trozos calculando su sha256 a la vez (memoria constante)."""
    h, size = hashlib.sha256(), 0
    with z.open(name, "w", force_zip64=True) as out:
        if isinstance(src, (bytes, bytearray)):
            out.write(src)
            h.update(src)
            size = len(src)
        else:
            with open(src, "rb") as fh:
                for trozo in iter(lambda: fh.read(_TROZO), b""):
                    out.write(trozo)
                    h.update(trozo)
                    size += len(trozo)
    return {"sha256": h.hexdigest(), "size": size}


def _sha_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for trozo in iter(lambda: fh.read(_TROZO), b""):
            h.update(trozo)
    return h.hexdigest()


def _claim_path(dest: Path, base: str, ext: str) -> Path:
    """N3-017: nombre final ÚNICO por operación. Reserva con O_EXCL (nunca pisa otra copia hecha en el mismo segundo)."""
    n = 0
    while True:
        ruta = dest / (f"{base}{ext}" if n == 0 else f"{base}-{n}{ext}")
        try:
            os.close(os.open(ruta, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
            return ruta
        except FileExistsError:
            n += 1
            if n > 10_000:
                raise BackupError("No se pudo reservar un nombre de copia libre.") from None


def _write_zip(target, app, files, counts, avisos, cifrada: bool) -> dict:
    hashes: dict[str, dict] = {}
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
        for n, src in sorted(files.items()):
            hashes[n] = _write_member(z, n, src)
        avisos_final = avisos + ([] if cifrada else ["La copia no está cifrada: guárdala en un disco cifrado."])
        manifest = {
            "app": APP,
            "format": FORMAT,
            "app_version": getattr(app.state.settings, "app_version", "?"),
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "encrypted": cifrada,
            "files": hashes,
            "counts": counts,
            "excluded": EXCLUIDO,
            "warnings": avisos_final,
        }
        z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return manifest


async def build(app, dest_dir: Path | None = None, *, prefix: str = "andromeda-backup", password: str | None = None) -> dict:
    """Genera la copia. CORE-09: en streaming (hash incremental, el manifiesto se escribe al final) y, con `password`,
    cifrada (AES-256-GCM STREAM + scrypt, ver core/backup_crypto.py). N3-016: el .zip se cifra MIENTRAS se escribe
    (el zip admite salida no «seekable»): ningún .zip en claro toca el disco en una copia cifrada. N3-017: nombres
    finales y temporales únicos por operación (mkstemp / O_EXCL); solo se limpia lo propio."""
    from app.data import backup_crypto
    if password and not backup_crypto.available():
        raise BackupError("No se pueden crear copias cifradas: falta la biblioteca de cifrado.")
    if password and len(password) < backup_crypto.MIN_PASSWORD:
        raise BackupError(f"La contraseña debe tener al menos {backup_crypto.MIN_PASSWORD} caracteres.")
    files, counts, avisos = await _collect(app)
    dest = Path(dest_dir) if dest_dir else backups_dir(app)
    dest.mkdir(parents=True, exist_ok=True)
    base = f"{prefix}-{time.strftime('%Y%m%d-%H%M%S')}"
    ruta = _claim_path(dest, base, ".zip.enc" if password else ".zip")
    nombre = ruta.name
    tmp: Path | None = None
    try:
        if password:
            with backup_crypto.encrypt_stream(ruta, password) as sink:
                manifest = _write_zip(sink, app, files, counts, avisos, True)
        else:
            fd, t = tempfile.mkstemp(prefix=f".{nombre}.", suffix=".tmp", dir=str(dest))
            os.close(fd)
            tmp = Path(t)
            manifest = _write_zip(tmp, app, files, counts, avisos, False)
            os.replace(tmp, ruta)
            tmp = None
    except BaseException:
        with contextlib.suppress(OSError):
            ruta.unlink()                                  # solo el nombre reservado por ESTA operación
        raise
    finally:
        if tmp is not None:
            with contextlib.suppress(OSError):
                tmp.unlink()
    from app.security.body_limits import BACKUP_UPLOAD
    if ruta.stat().st_size > BACKUP_UPLOAD:                # SEC-05: coherencia con lo que se puede volver a subir
        manifest["warnings"].append(f"La copia ocupa más de {BACKUP_UPLOAD // 2**20} MB: no se podrá subir desde la "
                                    "interfaz; restáurala desde la lista de copias de este equipo.")
    return {"path": str(ruta), "name": nombre, "size": ruta.stat().st_size, "sha256": _sha_file(ruta),
            "encrypted": bool(password), "counts": counts, "excluded": EXCLUIDO, "warnings": manifest["warnings"]}


# ── abrir y verificar ───────────────────────────────────────────────────────
class BackupNeedsPassword(Exception):
    pass


@contextlib.contextmanager
def plain_copy(path: Path, password: str | None = None):
    """Ruta a la copia EN CLARO: la misma si no está cifrada; si lo está, la descifra (y autentica) en un temporal 0600
    de la carpeta de copias que se borra al salir, pase lo que pase. Contraseña errónea → BackupError, sin tocar nada."""
    from app.data import backup_crypto
    path = Path(path)
    if not backup_crypto.is_encrypted(path):
        yield path
        return
    if not password:
        raise BackupNeedsPassword("La copia está cifrada: escribe su contraseña.")
    fd, t = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".dec", dir=str(path.parent))   # N3-017: único por operación
    os.close(fd)
    tmp = Path(t)
    try:
        try:
            backup_crypto.decrypt_file(path, tmp, password)
        except backup_crypto.WrongPassword as exc:
            raise BackupError(str(exc)) from None
        except backup_crypto.BackupCryptoError as exc:
            raise BackupError(str(exc)) from None
        yield tmp
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def _open(path: Path) -> tuple[zipfile.ZipFile, dict]:
    try:
        z = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError):
        raise BackupError("El archivo no es una copia de Andromeda (no es un .zip válido).") from None
    infos = z.infolist()
    if len(infos) > MAX_MEMBERS:
        raise BackupError("La copia tiene demasiados archivos; no se abre.")
    if sum(i.file_size for i in infos) > MAX_TOTAL:
        raise BackupError("La copia ocupa demasiado descomprimida (más de 2 GB); no se abre.")
    for i in infos:
        if i.is_dir():
            continue
        if not _safe_name(i.filename):
            raise BackupError(f"La copia contiene una ruta no permitida ({i.filename[:60]}); no se abre.")
        if i.file_size > MAX_MEMBER:
            raise BackupError(f"«{i.filename[:60]}» es demasiado grande; no se abre.")
    try:
        manifest = json.loads(z.read("manifest.json"))
    except (KeyError, ValueError):
        raise BackupError("Falta o está dañado el manifiesto: no parece una copia de Andromeda.") from None
    if manifest.get("app") != APP:
        raise BackupError("La copia es de otra aplicación.")
    if int(manifest.get("format", 0)) > FORMAT:
        raise BackupError("La copia es de una versión más nueva de Andromeda: actualiza la app para abrirla.")
    return z, manifest


def _read_verified(z: zipfile.ZipFile, manifest: dict, name: str) -> bytes | None:
    meta = manifest.get("files", {}).get(name)
    if meta is None:
        return None
    try:
        info = z.getinfo(name)
    except KeyError:
        raise BackupError(f"Falta «{name}» en la copia.") from None
    with z.open(info) as fh:
        data = fh.read(MAX_MEMBER + 1)
    if len(data) > MAX_MEMBER or _sha(data) != meta.get("sha256"):
        raise BackupError(f"«{name}» está dañado o fue modificado (el hash no coincide). No se restaura nada.")
    return data


def _verify_member(z: zipfile.ZipFile, manifest: dict, name: str) -> None:
    """CORE-09: hash incremental sin cargar el miembro entero en memoria."""
    meta = manifest.get("files", {}).get(name) or {}
    try:
        info = z.getinfo(name)
    except KeyError:
        raise BackupError(f"Falta «{name}» en la copia.") from None
    h, n = hashlib.sha256(), 0
    with z.open(info) as fh:
        for trozo in iter(lambda: fh.read(_TROZO), b""):
            h.update(trozo)
            n += len(trozo)
            if n > MAX_MEMBER:
                break
    if n > MAX_MEMBER or h.hexdigest() != meta.get("sha256"):
        raise BackupError(f"«{name}» está dañado o fue modificado (el hash no coincide). No se restaura nada.")


def verify(path: Path) -> dict:
    z, manifest = _open(Path(path))
    with z:
        for n in manifest.get("files", {}):
            _verify_member(z, manifest, n)
        ajenos = [i.filename for i in z.infolist() if not i.is_dir() and i.filename != "manifest.json"
                  and i.filename not in manifest.get("files", {})]
    if ajenos:
        raise BackupError(f"La copia contiene archivos que el manifiesto no declara ({ajenos[0][:60]}).")
    return manifest


# ── SEC-10: escaneo de lo que entra al restaurar ───────────────────────────
QUARANTINE_DIR = "user_skills_quarantine/"


def _scan_entrantes(z: zipfile.ZipFile, manifest: dict) -> dict:
    """Pasa por el escáner de skills (sin ejecutar nada) cada skill y cada archivo de proyecto de la copia.
    Devuelve {"skills": {nombre: {"high": n, "findings": [...]}}, "projects": {"high": n, "findings": [...]}}.
    Una skill con algún hallazgo de gravedad alta se restaura en cuarentena (no se carga)."""
    from app.skills import scanner
    from app.skills.spec import is_script
    skills: dict[str, list] = {}
    proyectos: list = []
    proy_alto: list[str] = []
    for n in manifest["files"]:
        if not n.startswith(DIRS):
            continue
        with z.open(n) as fh:                                              # CORE-09: nunca el archivo entero en memoria
            datos = fh.read(scanner.MAX_SCAN_BYTES + 1)
        partes = n.split("/")
        if n.startswith("user_skills/") and len(partes) >= 3:
            rel = "/".join(partes[2:])
            skills.setdefault(partes[1], []).extend(scanner.scan_file(rel, datos, script=is_script(rel)))
        else:
            hall = scanner.scan_file(n, datos, script=is_script(n))
            proyectos.extend(hall)
            if scanner.summarize(hall)["high"]:                             # AUD-S (S-03): archivo de proyecto con hallazgo alto
                proy_alto.append(n)
    resumen = {k: scanner.summarize(v) for k, v in skills.items()}
    return {"skills": resumen, "projects": scanner.summarize(proyectos),
            "quarantined": sorted(k for k, v in resumen.items() if v["high"]), "projects_blocked": sorted(proy_alto)}


# ── vista previa ────────────────────────────────────────────────────────────
async def _inspect_plain(app, path: Path) -> dict:
    manifest = verify(path)
    z, _ = _open(Path(path))
    with z:
        convs = json.loads(_read_verified(z, manifest, "conversations.json") or b"[]")
        mems = json.loads(_read_verified(z, manifest, "memories.json") or b"[]")
        names = [n for n in manifest["files"] if n.startswith(DIRS)]
        escaneo = _scan_entrantes(z, manifest)
    chats = getattr(app.state, "chat_store", None)
    existentes = {c.get("id") for c in (chats.list_conversations() if chats else [])}
    mem = getattr(app.state, "memory_store", None)
    actuales = set()
    if mem is not None:
        actuales = {_norm(m["content"]) for m in await mem.list_all(limit=1_000_000, include_superseded=True)}
    nuevas_m = [m for m in mems if _norm(m.get("content", "")) and _norm(m["content"]) not in actuales]
    base = data_dir(app)
    ya_archivos = [n for n in names if (base / n).exists()]
    return {
        "ok": True,
        "created_at": manifest.get("created_at"),
        "app_version": manifest.get("app_version"),
        "encrypted": bool(manifest.get("encrypted")),
        "conversations": {"total": len(convs), "nuevas": sum(1 for c in convs if c.get("id") not in existentes)},
        "memories": {"total": len(mems), "nuevas": len(nuevas_m), "duplicadas": len(mems) - len(nuevas_m)},
        "profile": "memory_profile.json" in manifest["files"],
        "settings": "ui_state.json" in manifest["files"],
        "files": {"total": len(names), "nuevos": len(names) - len(ya_archivos), "ya_existen": len(ya_archivos)},
        "excluded": manifest.get("excluded", []),
        "warnings": manifest.get("warnings", []),
        "scan": escaneo,                              # SEC-10: lo que se restauraría en cuarentena se ve antes
        "mode": "fusion: no se borra nada de lo que ya tienes",
    }


async def inspect(app, path: Path, *, password: str | None = None) -> dict:
    """Vista previa. Una copia cifrada sin contraseña devuelve `needs_password` en vez de abrirse."""
    from app.data import backup_crypto
    if backup_crypto.is_encrypted(Path(path)) and not password:
        return {"ok": False, "needs_password": True, "encrypted": True}
    with plain_copy(path, password) as plano:
        rep = await _inspect_plain(app, plano)
    rep["encrypted"] = backup_crypto.is_encrypted(Path(path))
    return rep


# ── restaurar ───────────────────────────────────────────────────────────────
async def restore(app, path: Path, *, profile: bool = False, settings: bool = False, password: str | None = None) -> dict:
    """Restaura (fusión). Contraseña errónea → BackupError ANTES de tocar nada: se descifra y verifica todo primero."""
    try:
        with plain_copy(path, password) as plano:
            return await _restore_plain(app, plano, profile=profile, settings=settings)
    except BackupNeedsPassword as exc:
        raise BackupError(str(exc)) from None

_MEM_STR = ("source", "category", "origin", "created_at", "valid_until")


def _bad(que: str) -> BackupError:
    return BackupError(f"{que} tiene un formato no válido. No se restaura nada.")


def _prep_conv(c) -> dict | None:
    """N3-018: esquema mínimo ANTES de escribir. None = se ignora (sin id o incógnito, como antes)."""
    if not isinstance(c, dict):
        raise _bad("Una conversación de la copia")
    cid = c.get("id")
    if cid is not None and not isinstance(cid, str):
        raise _bad("Una conversación de la copia")
    msgs = c.get("messages")
    if msgs is not None and not (isinstance(msgs, list) and all(isinstance(m, dict) for m in msgs)):
        raise _bad("Una conversación de la copia")
    return c if cid and not c.get("incognito") else None


def _prep_mem(m) -> dict | None:
    if not isinstance(m, dict):
        raise _bad("Una memoria de la copia")
    contenido = m.get("content")
    if not contenido:
        return None
    if not isinstance(contenido, str):
        raise _bad("Una memoria de la copia")
    for k in _MEM_STR:
        if m.get(k) is not None and not isinstance(m[k], str):
            raise _bad("Una memoria de la copia")
    try:
        imp = float(m.get("importance") if m.get("importance") is not None else 0.5)
        conf = None if m.get("confidence") is None else float(m["confidence"])
    except (TypeError, ValueError):
        raise _bad("Una memoria de la copia") from None
    if not math.isfinite(imp) or (conf is not None and not math.isfinite(conf)):
        raise _bad("Una memoria de la copia")
    return {"content": contenido, "source": m.get("source") or "import", "category": m.get("category") or "general",
            "importance": imp, "origin": m.get("origin") or "user", "created_at": m.get("created_at"),
            "valid_until": m.get("valid_until"), "confidence": conf}


def _load_json_list(z, manifest, name: str) -> list:
    try:
        v = json.loads(_read_verified(z, manifest, name) or b"[]")
    except (ValueError, UnicodeDecodeError):
        raise _bad(f"«{name}»") from None
    if not isinstance(v, list):
        raise _bad(f"«{name}»")
    return v


def _copy_atomic(z: zipfile.ZipFile, n: str, destino: Path) -> None:
    """Escribe en un temporal único y renombra: un fallo de disco no deja un archivo truncado que el reintento daría por bueno."""
    fd, t = tempfile.mkstemp(prefix=f".{destino.name}.", suffix=".part", dir=str(destino.parent))
    try:
        with z.open(n) as src, os.fdopen(fd, "wb") as dst:          # CORE-09: por trozos (ya verificado)
            shutil.copyfileobj(src, dst, _TROZO)
        os.replace(t, destino)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(t)
        raise


async def _restore_plain(app, path: Path, *, profile: bool = False, settings: bool = False) -> dict:
    """Fusiona la copia con los datos actuales. N3-018: PREVALIDA todo (hashes, esquema, destinos, JSON de perfil/ajustes)
    antes de escribir; un payload inválido no cambia nada. Los archivos se escriben atómicamente. Si una escritura falla
    a medias el resultado es un PARCIAL declarado (BackupError con lo hecho y la copia de seguridad); reintentar no
    duplica porque la fusión omite lo que ya existe. No hay rollback entre almacenes (SQLite de chats, memorias y disco)."""
    ruta = Path(path)
    manifest = verify(ruta)                       # si algo no cuadra, aquí salta y no se toca nada
    z, _ = _open(ruta)
    base = data_dir(app)
    with z:
        escaneo = _scan_entrantes(z, manifest)
        cuarentena = set(escaneo["quarantined"])
        bloqueados = set(escaneo.get("projects_blocked") or [])       # AUD-S: no se restauran archivos de proyecto con hallazgo alto
        convs = [c for c in (_prep_conv(x) for x in _load_json_list(z, manifest, "conversations.json")) if c]
        mems = [m for m in (_prep_mem(x) for x in _load_json_list(z, manifest, "memories.json")) if m]
        plan_archivos: list[tuple[str, Path]] = []
        for n in manifest["files"]:
            if n.startswith(DIRS):
                partes = n.split("/")
                n_dest = QUARANTINE_DIR + "/".join(partes[1:]) if (n.startswith("user_skills/") and len(partes) >= 3
                                                                   and partes[1] in cuarentena) else n   # SEC-10
                destino = (base / n_dest).resolve()
                if base.resolve() not in destino.parents:
                    raise BackupError("ruta fuera de la carpeta de datos")
                if n in bloqueados:
                    continue
                plan_archivos.append((n, destino))
        plan_opciones: list[tuple[str, Path, str, bytes]] = []
        for opcion, nombre, clave in ((profile, "memory_profile.json", "profile"), (settings, "ui_state.json", "settings")):
            if nombre in manifest["files"]:
                destino = base / nombre
                if opcion or not destino.exists() or destino.stat().st_size < 3:
                    datos = _read_verified(z, manifest, nombre) or b"{}"
                    try:
                        nuevo = json.loads(datos)
                    except (ValueError, UnicodeDecodeError):
                        raise _bad(f"«{nombre}»") from None
                    if not isinstance(nuevo, dict):
                        raise _bad(f"«{nombre}»")
                    if nombre == "ui_state.json" and destino.exists():
                        try:
                            actual = json.loads(destino.read_text(encoding="utf-8"))
                            nuevo.update({k: v for k, v in actual.items() if not opcion})
                            datos = json.dumps(nuevo, ensure_ascii=False, indent=2).encode()
                        except ValueError:
                            pass
                    plan_opciones.append((nombre, destino, clave, datos))

        seguridad = await build(app, prefix="andromeda-pre-restauracion")       # la copia de seguridad va tras validar
        res = {"safety_copy": seguridad["path"], "conversations": 0, "memories": 0, "memories_skipped": 0,
               "files": 0, "files_skipped": 0, "profile": False, "settings": False, "scan": escaneo}
        try:
            chats = getattr(app.state, "chat_store", None)
            if chats is not None:
                existentes = {c.get("id") for c in chats.list_conversations()}
                for c in convs:
                    if c["id"] not in existentes and chats.upsert_conversation(c):
                        res["conversations"] += 1

            mem = getattr(app.state, "memory_store", None)
            if mem is not None:
                vistos = {_norm(m["content"]) for m in await mem.list_all(limit=1_000_000, include_superseded=True)}
                for m in sorted(mems, key=lambda x: x.get("created_at") or ""):
                    k = _norm(m["content"])
                    if not k or k in vistos:
                        res["memories_skipped"] += 1
                        continue
                    vistos.add(k)
                    nuevo_id = await mem.add_fact(
                        m["content"], source=m["source"], category=m["category"], importance=m["importance"],
                        origin=m["origin"], created_at=m["created_at"], valid_until=m["valid_until"],
                        confidence=m["confidence"], decide=False, by="restauración")
                    if nuevo_id:
                        res["memories"] += 1

            for n, destino in plan_archivos:
                if destino.exists():
                    res["files_skipped"] += 1
                    continue
                destino.parent.mkdir(parents=True, exist_ok=True)
                _copy_atomic(z, n, destino)
                res["files"] += 1
            for nombre, destino, clave, datos in plan_opciones:
                tmp = destino.with_suffix(destino.suffix + ".tmp")
                tmp.write_bytes(datos)
                os.replace(tmp, destino)
                res[clave] = True
        except Exception as exc:                                  # noqa: BLE001 — parcial honesto, no éxito ni silencio
            raise BackupError(
                f"La restauración se interrumpió a medias ({type(exc).__name__}): ya se aplicó "
                f"{res['conversations']} conversación(es), {res['memories']} memoria(s) y {res['files']} archivo(s). "
                f"Puedes reintentar (no duplica lo ya restaurado). Copia de seguridad previa: {seguridad['path']}") from None
    return res


def list_backups(app) -> list[dict]:
    out = []
    copias = [*backups_dir(app).glob("andromeda-*.zip"), *backups_dir(app).glob("andromeda-*.zip.enc")]
    for f in sorted(copias, key=lambda p: p.stat().st_mtime, reverse=True):
        out.append({"name": f.name, "size": f.stat().st_size, "modified": f.stat().st_mtime,
                    "encrypted": f.name.endswith(".enc"),
                    "kind": "pre-restauración" if "pre-restauracion" in f.name else "copia"})
    return out


def last_backup(app) -> dict | None:
    b = [x for x in list_backups(app) if x["kind"] == "copia"]
    return b[0] if b else None


def copy_into_backups(app, data: bytes, filename: str = "importada") -> Path:
    """Guarda un .zip recibido (subida) en la carpeta de copias con un nombre propio (nunca el que manda el cliente)."""
    d = backups_dir(app)
    dest = d / f"andromeda-importada-{_sha(data)[:12]}.zip"
    dest.write_bytes(data)
    return dest



class BackupTooLarge(BackupError):
    """La subida supera el tope de la ruta."""


async def copy_stream_into_backups(app, upload, *, limite: int, trozo: int = 1024 * 1024) -> Path:
    """SEC-05: guarda una subida en la carpeta de copias leyendo por trozos (hash incremental, tope propio). Si supera
    el tope o falla, no deja ningún parcial. El nombre final sale del contenido, nunca del cliente."""
    import os
    import secrets as _secrets
    d = backups_dir(app)
    tmp = d / f".subida-{_secrets.token_hex(8)}.part"
    h, total = hashlib.sha256(), 0
    try:
        with open(tmp, "wb") as f:
            while True:
                bloque = await upload.read(trozo)
                if not bloque:
                    break
                total += len(bloque)
                if total > limite:
                    raise BackupTooLarge("el archivo es demasiado grande")
                h.update(bloque)
                f.write(bloque)
        from app.data import backup_crypto
        ext = ".zip.enc" if backup_crypto.is_encrypted(tmp) else ".zip"      # CORE-09: la cifrada conserva su marca
        dest = d / f"andromeda-importada-{h.hexdigest()[:12]}{ext}"
        os.replace(tmp, dest)
        return dest
    finally:
        if tmp.exists():
            tmp.unlink()


__all__ = ["BackupError", "BackupNeedsPassword", "BackupTooLarge", "plain_copy", "build", "inspect", "restore", "verify", "list_backups", "last_backup", "copy_into_backups",
           "copy_stream_into_backups"]
