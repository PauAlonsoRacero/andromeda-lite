"""core/data_owner.py — AND-218: directorio de datos con propietario único. Solo biblioteca estándar.

· `DataDirLock`: bloqueo del sistema operativo (reutiliza `single_instance.InstanceLock`) sobre `<datos>/.andromeda-owner.lock`; el segundo
  proceso se niega y NOMBRA al dueño (pid, inicio, equipo) leído de `<datos>/.andromeda-owner.json`.
· `check_not_synced`: rechaza un directorio de datos dentro de OneDrive/iCloud/Dropbox/Google Drive… (reutiliza `workspace.sync_provider`,
  detección por nombre de ruta) con código de salida `EXIT_SYNCED`; se acepta el riesgo SOLO con `ANDROMEDA_ALLOW_SYNCED_DATA=1`.
· `rebuild_index`: construye un índice nuevo APARTE, lo valida y lo intercambia atómicamente; si la construcción o la validación fallan
  (o se interrumpe) el índice anterior queda intacto. Conserva `KEEP_COPIES`=3 copias.
· `guarded_rebuild`: una carpeta de documentos ausente o vacía NO vacía el índice.
· `self_heal`: reconstruye solo si ≥ `min_failures` sondas INDEPENDIENTES fallan (una sonda rota no basta).
· `claim_data_dir` / `enforce_at_startup`: lo que llama el arranque.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import time
import uuid
from pathlib import Path
from typing import Callable

EXIT_BUSY = 75                  # EX_TEMPFAIL: otro proceso es el dueño
EXIT_SYNCED = 78                # EX_CONFIG: carpeta sincronizada sin aceptar el riesgo
ALLOW_SYNC_ENV = "ANDROMEDA_ALLOW_SYNCED_DATA"
LOCK_NAME = ".andromeda-owner.lock"
OWNER_NAME = ".andromeda-owner.json"
KEEP_COPIES = 3


class DataDirError(Exception):
    def __init__(self, code: str, message: str, exit_code: int, owner: dict | None = None):
        super().__init__(message)
        self.code, self.exit_code, self.owner = code, exit_code, owner


class DataDirBusy(DataDirError):
    pass


class DataDirSynced(DataDirError):
    pass


# ── carpeta sincronizada ───────────────────────────────────────────────────────────────────────────────────────
def check_not_synced(path, *, allow: bool | None = None) -> str | None:
    """Devuelve el proveedor si la carpeta está sincronizada y se aceptó el riesgo; lanza `DataDirSynced` si no se aceptó."""
    from app.core.workspace import sync_provider
    p = Path(path).expanduser()
    prov = sync_provider(p)
    if prov is None:
        try:
            prov = sync_provider(p.resolve())                  # un enlace simbólico hacia OneDrive también cuenta
        except OSError:
            prov = None
    if prov is None:
        return None
    if allow is None:
        allow = os.environ.get(ALLOW_SYNC_ENV, "").strip().lower() in ("1", "true", "yes", "si", "sí")
    if allow:
        return prov
    raise DataDirSynced("synced_folder", f"El directorio de datos {p} está en una carpeta sincronizada ({prov}): SQLite y el índice "
                        f"se corrompen con la sincronización. Elige otra carpeta o acepta el riesgo con {ALLOW_SYNC_ENV}=1.", EXIT_SYNCED)


# ── propietario único ──────────────────────────────────────────────────────────────────────────────────────────
def read_owner(data_dir) -> dict | None:
    try:
        d = json.loads((Path(data_dir) / OWNER_NAME).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


class DataDirLock:
    def __init__(self, data_dir):
        self.dir = Path(data_dir)
        self._lock = None

    def acquire(self) -> DataDirLock:
        from app.platform_support.fsutil import atomic_write_json
        from app.core.single_instance import AlreadyRunning, InstanceLock
        self.dir.mkdir(parents=True, exist_ok=True)
        lk = InstanceLock(self.dir / LOCK_NAME)
        try:
            lk.acquire()
        except AlreadyRunning:
            o = read_owner(self.dir) or {}
            quien = f"pid {o.get('pid', '?')} en {o.get('host', '?')} desde {o.get('started', '?')}"
            raise DataDirBusy("busy", f"El directorio de datos {self.dir} ya tiene dueño ({quien}). Ciérralo antes de abrir otro proceso.",
                              EXIT_BUSY, o or None) from None
        self._lock = lk
        atomic_write_json(self.dir / OWNER_NAME, {"pid": os.getpid(), "host": socket.gethostname(),
                                                  "started": time.strftime("%Y-%m-%dT%H:%M:%S%z")})
        return self

    def release(self) -> None:
        if self._lock is not None:
            o = read_owner(self.dir)
            if o and o.get("pid") == os.getpid():
                try:
                    (self.dir / OWNER_NAME).unlink()
                except OSError:
                    pass
            self._lock.release()
            self._lock = None

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *a):
        self.release()


_held: DataDirLock | None = None


def claim_data_dir(data_dir=None, *, allow_sync: bool | None = None) -> DataDirLock:
    """Comprueba carpeta sincronizada y toma la propiedad. Idempotente en el mismo proceso."""
    global _held
    if data_dir is None:
        from app.platform_support.paths import ensure_data_dir
        data_dir = ensure_data_dir()
    d = Path(data_dir)
    if _held is not None and _held.dir == d:
        return _held
    check_not_synced(d, allow=allow_sync)
    _held = DataDirLock(d).acquire()
    return _held


def enforce_at_startup(logger=None, *, environ=None) -> DataDirLock | None:
    """Para el arranque: en tests no se toma salvo ANDROMEDA_FORCE_OWNER=1. Ante un fallo sale con el código de AND-218."""
    env = os.environ if environ is None else environ
    if env.get("ANDROMEDA_ENVIRONMENT") == "test" and env.get("ANDROMEDA_FORCE_OWNER") != "1":
        return None
    try:
        return claim_data_dir()
    except DataDirError as e:
        if logger:
            logger.critical(str(e))
        raise SystemExit(e.exit_code) from e


def release_data_dir() -> None:
    global _held
    if _held is not None:
        _held.release()
        _held = None


# ── reconstrucción atómica del índice ──────────────────────────────────────────────────────────────────────────
def _rm(p: Path) -> None:
    if p.is_dir() and not p.is_symlink():
        shutil.rmtree(p, ignore_errors=True)
    else:
        try:
            p.unlink()
        except OSError:
            pass


def _backups(index: Path) -> list[Path]:
    return sorted(index.parent.glob(index.name + ".bak-*"), key=lambda x: x.name)


def rebuild_index(index_path, build: Callable[[Path], None], validate: Callable[[Path], bool], *, keep: int = KEEP_COPIES) -> dict:
    """`build(tmp)` escribe un índice NUEVO en `tmp` (archivo o carpeta); `validate(tmp)` debe dar True. Solo entonces se intercambia."""
    index = Path(index_path)
    index.parent.mkdir(parents=True, exist_ok=True)
    tmp = index.parent / f"{index.name}.new-{uuid.uuid4().hex[:8]}"
    try:
        build(tmp)
        if not tmp.exists() or not validate(tmp):
            _rm(tmp)
            return {"status": "invalid", "swapped": False}
    except BaseException:                       # interrumpida (incluye KeyboardInterrupt): el anterior queda como estaba
        _rm(tmp)
        raise
    bak = None
    if index.exists():
        bak = index.parent / f"{index.name}.bak-{time.strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:4]}"
        if index.is_dir():
            os.replace(index, bak)               # carpeta: dos renombrados; si el segundo falla se restaura el primero
            try:
                os.replace(tmp, index)
            except OSError:
                os.replace(bak, index)
                _rm(tmp)
                raise
        else:
            shutil.copy2(index, bak)
            os.replace(tmp, index)               # archivo: un solo os.replace atómico
    else:
        os.replace(tmp, index)
    for old in _backups(index)[:-keep] if keep > 0 else _backups(index):
        _rm(old)
    return {"status": "rebuilt", "swapped": True, "backup": str(bak) if bak else None}


def _has_documents(docs_dir) -> bool:
    d = Path(docs_dir) if docs_dir else None
    if d is None or not d.is_dir():
        return False
    try:
        for f in d.rglob("*"):
            if f.is_file() and not f.name.startswith(".") and f.stat().st_size > 0:
                return True
    except OSError:
        return False
    return False


def guarded_rebuild(index_path, docs_dir, build, validate, *, keep: int = KEEP_COPIES) -> dict:
    """Una carpeta de documentos ausente o vacía no vacía el índice: no se reconstruye (p. ej. disco desmontado)."""
    if not _has_documents(docs_dir):
        return {"status": "skipped_empty_docs", "swapped": False}
    return rebuild_index(index_path, build, validate, keep=keep)


def self_heal(index_path, probes: list[Callable[[Path], bool]], build, validate, *, min_failures: int = 2, keep: int = KEEP_COPIES) -> dict:
    """Autorreparación solo tras sondas independientes: una sola sonda que falla (o que lanza) no basta."""
    fallos = 0
    for pr in probes:
        try:
            ok = bool(pr(Path(index_path)))
        except Exception:      # noqa: BLE001 — una sonda rota cuenta como fallo de esa sonda, no como evidencia única
            ok = False
        fallos += 0 if ok else 1
    if len(probes) < min_failures or fallos < min_failures:
        return {"status": "healthy_or_inconclusive", "failed_probes": fallos, "swapped": False}
    r = rebuild_index(index_path, build, validate, keep=keep)
    r["failed_probes"] = fallos
    return r
