"""version_store.py — historial de versiones y deshacer por turno (§4.26, Anexo D rev. 9).

Almacén propio direccionado por contenido (sha256 + zlib, sin duplicados) con índice
SQLite. Cada cambio registra su `antes` y su `después`; `restore` deshace un punto
de control de más reciente a más antiguo, detecta conflictos con ediciones a mano y
guarda antes lo que va a pisar (se puede deshacer el deshacer).

Sobre el prototipo del Anexo D añade: clave de ruta normalizada (NFC + sin mayúsculas,
§4.26-7), enlaces duros rechazados, operación `move` (conserva el linaje), versiones
fijadas que `gc()` no borra y cerrojo de archivo entre procesos (app y CLI a la vez).
"""
from __future__ import annotations

from app.platform_support import paths as _paths
import contextlib
import difflib
import functools
import hashlib
import logging
import os
import re
import sqlite3
import tempfile
import threading
import time
import unicodedata
import zlib
from pathlib import Path

from collections import OrderedDict

from app.core.db import open_db

MAX_FILE_BYTES = 10 * 1024 * 1024      # no se versionan archivos mayores (se avisa)
KEEP_CHECKPOINTS = 100                  # como Claude Code
KEEP_DAYS = 30
MAX_STORE_BYTES = 1024 * 1024 * 1024
_TMP_PREFIX = ".andromeda-tmp-"
_log = logging.getLogger(__name__)


class VersionError(Exception):
    pass


class HunkUnsupported(VersionError):
    """El archivo no se puede revisar por bloques (nuevo, borrado, movido, binario, demasiado grande…): solo por archivo."""


class HunkStale(VersionError):
    """El bloque pedido ya no existe tal como lo vio la interfaz (otro turno o la lista cambió): hay que recargar."""


def _read_umask() -> int:
    m = os.umask(0o022)
    os.umask(m)
    return m


_UMASK = _read_umask()                  # se lee una vez al importar (os.umask es global del proceso: no se toca en caliente)


def target_mode(path: Path) -> int:
    """AUD-FILES-01: permisos que debe tener el archivo tras una escritura atómica. `mkstemp` crea el temporal con 0600 y
    `os.replace` lo dejaba así: editar `run.sh` le quitaba el +x y todo archivo nuevo salía 0600 en vez de respetar la umask."""
    try:
        return path.stat().st_mode & 0o7777
    except OSError:
        return 0o666 & ~_UMASK


def atomic_write(path: Path, data: bytes, *, keep_mode: bool = False) -> None:
    """Temporal en el mismo directorio + fsync + os.replace: queda el archivo viejo o el nuevo. `keep_mode`: el resultado conserva
    los permisos del archivo que sustituye (o los de la umask si es nuevo); sin él queda 0600 (objetos internos del historial)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=_TMP_PREFIX)
    try:
        if keep_mode:
            with contextlib.suppress(OSError):
                os.chmod(tmp, target_mode(path))
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def path_key(rel: str) -> str:
    """Clave de índice: NFC, separadores '/', sin distinguir mayúsculas (macOS/Windows)."""
    return unicodedata.normalize("NFC", rel.replace("\\", "/")).casefold()


from app.platform_support.volume_probe import _probe_volume  # noqa: E402,F401  (sondeo memorizado por volumen)


class _FileLock:
    """Cerrojo entre procesos sobre un archivo (fcntl en POSIX, msvcrt en Windows)."""

    def __init__(self, path: Path):
        self.path = path
        self._fh = None

    def acquire(self) -> None:
        self._fh = open(self.path, "a+b")  # noqa: SIM115
        if os.name == "nt":
            import msvcrt
            self._fh.seek(0)
            while True:
                try:
                    msvcrt.locking(self._fh.fileno(), msvcrt.LK_LOCK, 1)
                    return
                except OSError:
                    time.sleep(0.05)
        else:
            import fcntl
            fcntl.flock(self._fh.fileno(), fcntl.LOCK_EX)

    def release(self) -> None:
        if self._fh is None:
            return
        try:
            if os.name == "nt":
                import msvcrt
                self._fh.seek(0)
                msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
        finally:
            self._fh.close()
            self._fh = None


def _bajo_cerrojo(fn):
    """Lecturas bajo el cerrojo del almacén: `store_for` cierra desde OTRO hilo la conexión de los almacenes que expulsa, y
    cerrar una conexión sqlite3 mientras otro hilo recorre su cursor da «Cannot operate on a closed database» o un segfault."""
    @functools.wraps(fn)
    def envuelta(self, *a, **k):
        with self._lock:
            return fn(self, *a, **k)
    return envuelta


class VersionStore:
    def __init__(self, root: Path, store_dir: Path):
        self.root = Path(root).resolve()
        self.dir = Path(store_dir)
        (self.dir / "objects").mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._flock = _FileLock(self.dir / "store.lock")
        self._depth = 0
        self._db = None
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS checkpoints(id INTEGER PRIMARY KEY, conv TEXT, turn TEXT, label TEXT,
          created REAL, pinned INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS changes(id INTEGER PRIMARY KEY, cp INTEGER REFERENCES checkpoints(id) ON DELETE CASCADE,
          path TEXT, pkey TEXT, op TEXT, before TEXT, after TEXT, tool TEXT, ts REAL, src TEXT);
        CREATE INDEX IF NOT EXISTS ch_pkey ON changes(pkey, ts);
        CREATE INDEX IF NOT EXISTS ch_cp ON changes(cp);
        CREATE TABLE IF NOT EXISTS reviews(cp INTEGER REFERENCES checkpoints(id) ON DELETE CASCADE, pkey TEXT, path TEXT, state TEXT, ts REAL,
          PRIMARY KEY(cp, pkey));
        CREATE TABLE IF NOT EXISTS hunk_reviews(cp INTEGER REFERENCES checkpoints(id) ON DELETE CASCADE, pkey TEXT, hunk INTEGER, hid TEXT,
          state TEXT, ts REAL, PRIMARY KEY(cp, pkey, hunk));
        CREATE TABLE IF NOT EXISTS pending(id INTEGER PRIMARY KEY, cp INTEGER, op TEXT, path TEXT, src TEXT,
          before TEXT, after TEXT, tool TEXT, extra TEXT, ts REAL);
        CREATE TABLE IF NOT EXISTS externals(id INTEGER PRIMARY KEY, cp INTEGER REFERENCES checkpoints(id) ON DELETE CASCADE,
          path TEXT, pkey TEXT, kind TEXT, tool TEXT, ts REAL);
        CREATE INDEX IF NOT EXISTS ex_cp ON externals(cp);""")
        self._mode = self._detect_mode()
        if "origin" not in {r[1] for r in self.db.execute("PRAGMA table_info(checkpoints)")}:     # N42-006: migración (columna nueva, nula)
            self.db.execute("ALTER TABLE checkpoints ADD COLUMN origin TEXT")
        with self._op():                       # N42-008: reconcilia lo que quedó a medias si el proceso murió
            self._migrate_keys()

    @property
    def db(self):
        """Conexión SQLite; se reabre si se cerró (lo hace `store_for` al expulsar almacenes viejos para no agotar
        descriptores: antes cada carpeta usada dejaba 3 abiertos para siempre y en macOS, con 256 por proceso, los tests y el
        banco de modelos acababan en «Too many open files»)."""
        with self._lock:                          # dos hilos que reabren a la vez abrían dos conexiones (y una quedaba huérfana)
            if self._db is None:
                self._db = open_db(self.dir / "index.db", check_same_thread=False)
                self._db.isolation_level = None   # autocommit: cada INSERT es atómico
            return self._db

    # ── clave de ruta por volumen (N42-007) ─────────────────────────────────
    def _detect_mode(self) -> str:
        caso, norm = _probe_volume(self.root)
        return f"c{int(caso)}n{int(norm)}"

    def key(self, rel: str) -> str:
        """Clave de índice según el volumen: solo pliega mayúsculas/normaliza Unicode si el volumen también lo hace."""
        k = rel.replace("\\", "/")
        if self._mode[3] == "1":
            k = unicodedata.normalize("NFC", k)
        if self._mode[1] == "1":
            k = k.casefold()
        return k

    @staticmethod
    def _key_mode(rel: str, mode: str) -> str:
        k = rel.replace("\\", "/")
        if mode[3] == "1":
            k = unicodedata.normalize("NFC", k)
        if mode[1] == "1":
            k = k.casefold()
        return k

    def _migrate_keys(self) -> None:
        """Si el modo del volumen cambió (o el almacén es anterior a esta clave: modo c1n1), recalcula pkey a partir de `path`,
        sin fusionar filas: las claves nuevas se derivan de la ruta real de cada fila."""
        self.db.execute("CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT)")
        row = self.db.execute("SELECT v FROM meta WHERE k='pkey_mode'").fetchone()
        previo = row[0] if row else "c1n1"
        if previo == self._mode:
            if row is None:
                self.db.execute("INSERT OR REPLACE INTO meta VALUES('pkey_mode',?)", (self._mode,))
            return
        self.db.execute("BEGIN IMMEDIATE")
        try:
            for cp, path, old in self.db.execute("SELECT DISTINCT cp,path,pkey FROM changes").fetchall():
                new = self.key(path)
                if new != old:
                    self.db.execute("UPDATE changes SET pkey=? WHERE cp=? AND path=? AND pkey=?", (new, cp, path, old))
                    self.db.execute("UPDATE OR IGNORE hunk_reviews SET pkey=? WHERE cp=? AND pkey=?", (new, cp, old))
            for cp, path, old in self.db.execute("SELECT cp,path,pkey FROM reviews").fetchall():
                new = self.key(path)
                if new != old:
                    self.db.execute("UPDATE OR IGNORE reviews SET pkey=? WHERE cp=? AND pkey=?", (new, cp, old))
            self.db.execute("INSERT OR REPLACE INTO meta VALUES('pkey_mode',?)", (self._mode,))
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    @contextlib.contextmanager
    def _op(self):
        """Exclusión mutua entre hilos (RLock) y procesos (archivo de cerrojo)."""
        with self._lock:
            if self._depth == 0:
                self._flock.acquire()
            self._depth += 1
            try:
                if self._depth == 1:
                    self._recover()
                yield
            finally:
                self._depth -= 1
                if self._depth == 0:
                    self._flock.release()

    # ── objetos ─────────────────────────────────────────────────────────────
    def _put(self, data: bytes) -> str:
        h = hashlib.sha256(data).hexdigest()
        p = self.dir / "objects" / h[:2] / h[2:]
        if not p.exists():
            atomic_write(p, zlib.compress(data, 6))
        return h

    def _get(self, h: str) -> bytes:
        p = self.dir / "objects" / h[:2] / h[2:]
        try:
            data = zlib.decompress(p.read_bytes())
        except FileNotFoundError:
            raise VersionError("la versión guardada ya no existe (limpieza por antigüedad o tamaño)") from None
        except zlib.error:
            raise VersionError("la versión guardada está dañada") from None
        if hashlib.sha256(data).hexdigest() != h:
            raise VersionError("la versión guardada está dañada")
        return data

    def get(self, h: str) -> bytes:
        return self._get(h)

    def _inside(self, rel: str) -> Path:
        if not rel or Path(rel).is_absolute() or rel.startswith(("/", "\\")):
            raise VersionError("ruta fuera del espacio de trabajo")
        raw = self.root / rel
        if raw.is_symlink():
            raise VersionError("los enlaces simbólicos no se versionan")
        p = raw.resolve()
        if p != self.root and self.root not in p.parents:
            raise VersionError("ruta fuera del espacio de trabajo")
        return p

    @staticmethod
    def _check_existing(p: Path) -> bytes:
        if p.is_dir():
            raise VersionError("la ruta es una carpeta")
        if p.stat().st_nlink > 1:
            raise VersionError("los enlaces duros no se versionan")
        if p.stat().st_size > MAX_FILE_BYTES:
            raise VersionError("el archivo existente es demasiado grande para versionarlo")
        return p.read_bytes()

    # ── N42-008: journal de intención (FS + DB no son una sola transacción) ─────
    def _check_cp(self, cp: int) -> None:
        if self.db.execute("SELECT 1 FROM checkpoints WHERE id=?", (cp,)).fetchone() is None:
            raise VersionError("el punto de control no existe")

    def _intent(self, cp, rel, op, before, after, tool, src=None, extra=None) -> int:
        """Anota la intención ANTES de tocar el disco. Los objetos (before/after/extra) ya están guardados."""
        return self.db.execute("INSERT INTO pending(cp,path,src,op,before,after,tool,extra,ts) VALUES(?,?,?,?,?,?,?,?,?)",
                               (cp, rel, src, op, before, after, tool, extra, time.time())).lastrowid

    def _drop(self, pid: int) -> None:
        with contextlib.suppress(sqlite3.Error):
            self.db.execute("DELETE FROM pending WHERE id=?", (pid,))

    def _commit(self, pid, cp, rel, op, before, after, tool, src=None, extra=None) -> None:
        """Fila(s) de cambio + borrado de la intención en UNA transacción SQL: o queda todo o sigue pendiente."""
        self.db.execute("BEGIN IMMEDIATE")
        try:
            if extra:                                            # mover sobre un destino: el destino se registra como borrado
                self._record(cp, rel, "delete", extra, None, tool)
            self._record(cp, rel, op, before, after, tool, src)
            self.db.execute("DELETE FROM pending WHERE id=?", (pid,))
            self.db.execute("COMMIT")
        except BaseException:
            with contextlib.suppress(sqlite3.Error):
                self.db.execute("ROLLBACK")
            raise

    def _happened(self, op, rel, src, after) -> bool:
        """¿Llegó el efecto al disco? Solo mira el estado actual; nunca repite la operación."""
        try:
            p = self._inside(rel)
            if op == "delete":
                return not p.exists()
            if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest() != after:
                return False
            return op != "move" or not self._inside(src).exists()
        except (VersionError, OSError):
            return False

    def _recover(self) -> None:
        """Se llama con el cerrojo de archivo tomado: toda fila pendiente es de una operación interrumpida."""
        rows = self.db.execute("SELECT id,cp,path,src,op,before,after,tool,extra FROM pending ORDER BY id").fetchall()
        for pid, cp, rel, src, op, before, after, tool, extra in rows:
            cp_ok = self.db.execute("SELECT 1 FROM checkpoints WHERE id=?", (cp,)).fetchone() is not None
            if not cp_ok or not self._happened(op, rel, src, after):
                self._drop(pid)                      # sin efecto (o cambió a mano después): no se inventa un cambio
                continue
            try:
                self._commit(pid, cp, rel, op, before, after, tool, src, extra)
            except Exception:                        # sigue pendiente; se reintenta en el siguiente acceso
                _log.warning("no se pudo reconciliar una operación pendiente del historial", exc_info=True)

    def _record(self, cp, rel, op, before, after, tool, src=None) -> None:
        self.db.execute("INSERT INTO changes(cp,path,pkey,op,before,after,tool,ts,src) VALUES(?,?,?,?,?,?,?,?,?)",
                        (cp, rel, self.key(rel), op, before, after, tool, time.time(), src))

    # ── puntos de control ───────────────────────────────────────────────────
    def begin(self, conv: str, turn: str, label: str = "", origin: str | None = None) -> int:
        """`origin`: en los puntos de compensación (undo/rewind), la conversación REAL a la que pertenecen (N42-006)."""
        with self._op():
            return self.db.execute("INSERT INTO checkpoints(conv,turn,label,created,origin) VALUES(?,?,?,?,?)",
                                   (conv, turn, label, time.time(), origin)).lastrowid

    _COMPENSA = ("undo", "rewind")
    _TURNO_COMPENSA = re.compile(r"^(?:undo|hunk|rewind)-(\d+)$")

    @_bajo_cerrojo
    def _origin_of(self, cp: int, _depth: int = 0) -> str | None:
        """Conversación real de un punto. Los de compensación llevan `origin`; los anteriores a la migración se deducen del padre
        que cita su `turn` («undo-<cp>», «hunk-<cp>», «rewind-<cp>»). Si no se puede resolver → None (se excluye, no se adivina)."""
        row = self.db.execute("SELECT conv,turn,origin FROM checkpoints WHERE id=?", (cp,)).fetchone()
        if row is None:
            return None
        conv, turn, origin = row
        if conv not in self._COMPENSA:
            return conv
        if origin:
            return origin
        m = self._TURNO_COMPENSA.match(turn or "")
        if m is None or _depth >= 20:
            return None
        return self._origin_of(int(m.group(1)), _depth + 1)

    def pin(self, cp: int, label: str | None = None, pinned: bool = True) -> None:
        with self._op():
            self.db.execute("UPDATE checkpoints SET pinned=?, label=COALESCE(?, label) WHERE id=?",
                            (1 if pinned else 0, label, cp))

    @_bajo_cerrojo
    def checkpoints(self, conv: str | None = None, limit: int = 100) -> list[dict]:
        q = ("SELECT c.id, c.conv, c.turn, c.label, c.created, c.pinned, "
             "(SELECT COUNT(*) FROM changes x WHERE x.cp=c.id) FROM checkpoints c ")
        args: tuple = ()
        if conv is not None:
            q += "WHERE c.conv=? "
            args = (conv,)
        rows = self.db.execute(q + "ORDER BY c.id DESC LIMIT ?", (*args, limit))
        return [dict(zip(("id", "conv", "turn", "label", "created", "pinned", "files"), r, strict=True)) for r in rows]

    # ── escritura ───────────────────────────────────────────────────────────
    def write(self, cp: int, rel: str, data: bytes, tool: str = "write_file") -> dict:
        """Guarda lo que había y escribe de forma atómica. Devuelve {op, before, after}."""
        with self._op():
            self._check_cp(cp)
            p = self._inside(rel)
            if len(data) > MAX_FILE_BYTES:
                raise VersionError("contenido demasiado grande")
            before, op = None, "create"
            if p.exists():
                old = self._check_existing(p)
                before, op = self._put(old), "modify"
                if old == data:
                    return {"op": "noop", "before": before, "after": before}
            after = self._put(data)
            pid = self._intent(cp, rel, op, before, after, tool)
            try:
                atomic_write(p, data, keep_mode=True)
            except BaseException:
                self._drop(pid)
                raise
            self._commit(pid, cp, rel, op, before, after, tool)
            return {"op": op, "before": before, "after": after}

    def delete(self, cp: int, rel: str, tool: str = "delete") -> dict:
        with self._op():
            self._check_cp(cp)
            p = self._inside(rel)
            if not p.is_file():
                raise VersionError("no existe")
            before = self._put(self._check_existing(p))
            pid = self._intent(cp, rel, "delete", before, None, tool)
            try:
                p.unlink()
            except BaseException:
                self._drop(pid)
                raise
            self._commit(pid, cp, rel, "delete", before, None, tool)
            return {"op": "delete", "before": before}

    def move(self, cp: int, src: str, dst: str, tool: str = "move", overwrite: bool = False) -> dict:
        """Renombra conservando el linaje. N42-004: con `overwrite` se validan origen y destino y se guardan sus objetos
        ANTES de mutar; el reemplazo es un único os.replace (nunca queda el destino ausente con el origen sin mover)."""
        with self._op():
            self._check_cp(cp)
            ps, pd = self._inside(src), self._inside(dst)
            if not ps.is_file():
                raise VersionError("el origen no existe")
            extra = None
            if pd.exists():
                if not overwrite or pd == ps:
                    raise VersionError("el destino ya existe")
                extra = self._put(self._check_existing(pd))
            h = self._put(self._check_existing(ps))
            pd.parent.mkdir(parents=True, exist_ok=True)
            pid = self._intent(cp, dst, "move", h, h, tool, src=src, extra=extra)
            try:
                os.replace(ps, pd)
            except BaseException:
                self._drop(pid)
                raise
            self._commit(pid, cp, dst, "move", h, h, tool, src=src, extra=extra)
            return {"op": "move", "before": h, "after": h}

    @_bajo_cerrojo
    def _path_of(self, change_id: int) -> str:
        r = self.db.execute("SELECT path FROM changes WHERE id=?", (change_id,)).fetchone()
        return r[0] if r else ""

    # ── historial, diff y restauración ──────────────────────────────────────
    @_bajo_cerrojo
    def history(self, rel: str) -> list[dict]:
        rows = self.db.execute(
            "SELECT id,cp,op,before,after,tool,ts,src FROM changes WHERE pkey=? OR "
            "(op='move' AND src IS NOT NULL) ORDER BY id DESC", (self.key(rel),))
        k = self.key(rel)
        return [dict(zip(("id", "cp", "op", "before", "after", "tool", "ts", "src"), r, strict=True)) for r in rows
                if r[7] is None or self.key(r[7]) == k or self.key(self._path_of(r[0])) == k]

    @_bajo_cerrojo
    def changes(self, cp: int) -> list[dict]:
        rows = self.db.execute("SELECT path,op,before,after,tool,ts,src FROM changes WHERE cp=? ORDER BY id", (cp,))
        return [dict(zip(("path", "op", "before", "after", "tool", "ts", "src"), r, strict=True)) for r in rows]

    def diff(self, a: str | None, b: str | None) -> str:
        def txt(h):
            if h is None:
                return []
            d = self._get(h)
            if b"\0" in d[:8192]:
                return None
            from app.platform_support.text_encoding import decode_lossy      # 30-nov: diff legible también en Windows-1252/Latin-1
            return decode_lossy(d).splitlines(keepends=True)
        ta, tb = txt(a), txt(b)
        if ta is None or tb is None:
            return "(archivo binario: sin vista de diferencias)"
        return "".join(difflib.unified_diff(ta, tb, "antes", "después"))

    @_bajo_cerrojo
    def restore_manifest(self, cp: int, conv: str) -> dict:
        if not conv or self._origin_of(cp) != conv:
            raise VersionError("El punto no pertenece a esta conversación")
        rows = self.changes(cp)
        if not rows:
            raise VersionError("El punto ya no contiene cambios")
        created = self.db.execute("SELECT created FROM checkpoints WHERE id=?", (cp,)).fetchone()[0]
        return {"id": cp, "created": created, "changes": [
            {"path": row["path"], "src": row["src"], "op": row["op"], "ts": row["ts"]}
            for row in rows
        ]}

    @_bajo_cerrojo
    def restore_confirmed(self, cp: int, conv: str, manifest: dict, paths: list[str]) -> dict:
        current = self.restore_manifest(cp, conv)
        known = {row["path"] for row in current["changes"]}
        if current != manifest or not paths or not set(paths) <= known:
            raise VersionError("Vuelve a revisar los archivos del punto")
        result = self.restore_files(cp, paths)
        if result["conflicts"]:
            result["diff"] = {}
            for path in result["conflicts"][:10]:
                previous = next(row["before"] for row in self.changes(cp) if row["path"] == path)
                target = self._get(previous) if previous else b""
                file = self._inside(path)
                if file.is_file():
                    with file.open("rb") as stream:
                        actual = stream.read(16385)
                else:
                    actual = b""
                if max(len(target), len(actual)) > 16384 or b"\0" in target + actual:
                    result["diff"][path] = "…"
                    continue
                rows = difflib.unified_diff(actual.decode(errors="replace").splitlines(),
                                            target.decode(errors="replace").splitlines(),
                                            "actual", "restaurado", lineterm="")
                result["diff"][path] = "\n".join(rows)[:12000]
        return result

    def restore(self, cp: int, force: bool = False) -> dict:
        """Deshace un punto (de más reciente a más antiguo). Guarda antes el estado actual."""
        with self._op():
            rows = self.db.execute("SELECT path,op,before,after,src FROM changes WHERE cp=? ORDER BY id DESC", (cp,)).fetchall()
            if not rows:
                raise VersionError("el punto no tiene cambios que deshacer")
            return self._undo(cp, rows, force, self._expected_map(cp, rows))

    def restore_files(self, cp: int, paths: list[str], force: bool = False) -> dict:
        """CODE-06: deshace SOLO los archivos indicados de un punto (rechazar por archivo). Misma garantía que `restore`: conflicto si el
        archivo cambió después de lo que hizo el agente, y antes de pisarlo se guarda su estado actual (se puede deshacer el deshacer)."""
        with self._op():
            keys = {self.key(p) for p in paths}
            rows = [r for r in self.db.execute("SELECT path,op,before,after,src FROM changes WHERE cp=? ORDER BY id DESC", (cp,)).fetchall()
                    if self.key(r[0]) in keys]
            if not rows:
                raise VersionError("ese archivo no pertenece a ese punto")
            return self._undo(cp, rows, force, self._expected_map(cp, rows))

    def _undo(self, cp: int, rows: list, force: bool, expected: dict[str, str | None] | None = None) -> dict:
        """`expected`: clave de ruta → hash que debe tener el archivo ahora (distinto del `después` registrado cuando se rechazaron bloques)."""
        conflicts, vistos = [], set()
        for path, _op, _before, after, _src in rows:               # rows va de más reciente a más antiguo: solo cuenta el ÚLTIMO cambio de cada ruta
            k = self.key(path)
            if k in vistos:
                continue
            vistos.add(k)
            p = self._inside(path)
            cur = hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None
            if cur != (expected[k] if expected and k in expected else after):
                conflicts.append(path)
        if conflicts and not force:
            return {"restored": [], "conflicts": sorted(set(conflicts)), "undo_cp": None}
        undo = self.begin("undo", f"undo-{cp}", f"deshacer {cp}", origin=self._origin_of(cp))
        done: list[str] = []
        for path, op, before, _after, src in rows:
            p = self._inside(path)
            if op == "create":
                if p.is_file():
                    self.delete(undo, path, "undo")
            elif op == "move":
                if p.is_file():
                    self.move(undo, path, src, "undo") if not self._inside(src).exists() \
                        else self.delete(undo, path, "undo")
                elif not self._inside(src).exists():
                    self.write(undo, src, self._get(before), "undo")
            else:                                    # modify o delete: volver al contenido anterior
                self.write(undo, path, self._get(before), "undo")
            if path not in done:
                done.append(path)
        for path in done:                                       # lo decidido por bloques ya no vale: el archivo vuelve a su estado de antes
            self.db.execute("DELETE FROM hunk_reviews WHERE cp=? AND pkey=?", (cp, self.key(path)))
        return {"restored": done, "conflicts": sorted(set(conflicts)), "undo_cp": undo}

    # ── rewind a un punto (CODE-07) ─────────────────────────────────────────
    def _rewind_scope(self, to_cp: int) -> tuple[dict, dict]:
        """Lo que hay que deshacer para estar como justo ANTES del punto `to_cp`: este y los posteriores de la MISMA conversación (y los
        puntos de deshacer/volver, que también movieron archivos). Devuelve (destino por ruta, estado actual esperado por ruta)."""
        row = self.db.execute("SELECT conv FROM checkpoints WHERE id=?", (to_cp,)).fetchone()
        if row is None:
            raise VersionError("ese punto no existe")
        # N42-006: este y los posteriores de la MISMA conversación, más SOLO las compensaciones que descienden de ella (no las de
        # otras conversaciones, que comparten los nombres genéricos «undo»/«rewind»).
        ids = [r[0] for r in self.db.execute("SELECT id,conv FROM checkpoints WHERE id>=? AND (conv=? OR conv IN ('undo','rewind')) ORDER BY id", (to_cp, row[0]))
               if r[1] == row[0] or self._origin_of(r[0]) == row[0]]
        if not ids:
            raise VersionError("el punto no tiene cambios que deshacer")
        marks = ",".join("?" * len(ids))
        rows = self.db.execute(f"SELECT path,op,before,after,src FROM changes WHERE cp IN ({marks}) ORDER BY id", ids).fetchall()  # nosec B608 — solo «?» generados; los valores van parametrizados
        if not rows:
            raise VersionError("el punto no tiene cambios que deshacer")
        first: dict[str, tuple[str, str | None]] = {}
        expected: dict[str, str | None] = {}
        for path, op, before, after, src in rows:
            k = self.key(path)
            if op == "create":
                first.setdefault(k, (path, None))
            elif op == "move":
                first.setdefault(k, (path, None))
                ks = self.key(src)
                first.setdefault(ks, (src, before))
                expected[ks] = None
            else:
                first.setdefault(k, (path, before))
            expected[k] = after
        return first, expected

    # ── CC-03: alcance honesto del deshacer ─────────────────────────────────
    # Lo que NO se registra (y por tanto «volver» no puede deshacer): efectos de comandos de shell, git, cualquier cosa fuera de la
    # carpeta, enlaces, archivos mayores que MAX_FILE_BYTES y ediciones a mano (estas se detectan como conflicto, no se revierten solas).
    COVERAGE_RECORDED = ("write_file", "edit_file", "apply_patch", "append_file", "delete", "move", "create_document", "edit_document")
    COVERAGE_NOT_REVERSIBLE = ("shell", "git", "outside_folder", "symlink", "hardlink", "oversize", "manual_edit", "background")
    EXTERNAL_KINDS = ("created", "modified", "deleted", "background", "unscanned", "oversize", "symlink", "hardlink")
    SHELL_SKIP_DIRS = frozenset({".git", "node_modules", ".andromeda", ".andromeda-worktrees", "__pycache__", ".venv", "venv", ".mypy_cache", ".pytest_cache"})
    SHELL_MAX_FILES = 20000
    MAX_EXTERNALS_PER_CALL = 200

    def coverage(self) -> dict:
        """Alcance exacto de los puntos de control (datos, no texto: la interfaz lo traduce)."""
        return {"recorded": list(self.COVERAGE_RECORDED), "not_reversible": list(self.COVERAGE_NOT_REVERSIBLE),
                "keep_checkpoints": KEEP_CHECKPOINTS, "keep_days": KEEP_DAYS, "max_file_bytes": MAX_FILE_BYTES,
                "binary": "whole_file", "hunk_review": "text_only"}

    def shell_snapshot(self) -> tuple[dict[str, tuple[int, int]], bool]:
        """(ruta → (mtime_ns, tamaño), truncado) de la carpeta, sin seguir enlaces ni entrar en .git/node_modules. Solo metadatos (barato)."""
        out: dict[str, tuple[int, int]] = {}
        stack = [self.root]
        while stack:
            d = stack.pop()
            try:
                it = list(os.scandir(d))
            except OSError:
                continue
            for e in it:
                try:
                    if e.is_symlink():
                        continue
                    if e.is_dir(follow_symlinks=False):
                        if e.name not in self.SHELL_SKIP_DIRS:
                            stack.append(Path(e.path))
                    elif e.is_file(follow_symlinks=False) and not e.name.startswith(_TMP_PREFIX):
                        if len(out) >= self.SHELL_MAX_FILES:
                            return out, True
                        st = e.stat(follow_symlinks=False)
                        out[Path(e.path).relative_to(self.root).as_posix()] = (st.st_mtime_ns, st.st_size)
                except OSError:
                    continue
        return out, False

    def note_external(self, cp: int | None, rel: str, kind: str, tool: str = "run_command") -> None:
        """Anota un efecto que este punto NO puede deshacer. `kind` ∈ EXTERNAL_KINDS. Sin punto (cp None) no hace nada."""
        if cp is None or kind not in self.EXTERNAL_KINDS:
            return
        with self._op():
            if self.db.execute("SELECT 1 FROM checkpoints WHERE id=?", (cp,)).fetchone() is None:
                return
            k = self.key(rel) if rel else ""
            if self.db.execute("SELECT 1 FROM externals WHERE cp=? AND pkey=? AND kind=?", (cp, k, kind)).fetchone():
                return
            self.db.execute("INSERT INTO externals(cp,path,pkey,kind,tool,ts) VALUES(?,?,?,?,?,?)", (cp, rel, k, kind, tool, time.time()))

    def note_shell_effects(self, cp: int | None, before: tuple[dict, bool], after: tuple[dict, bool], tool: str = "run_command") -> list[dict]:
        """Compara dos `shell_snapshot` y anota como NO reversibles los archivos que el comando creó, cambió o borró y que el almacén no
        registró en este punto (si ya se editaron con write_file/edit_file en el mismo turno, «volver» los restaura y no cuentan)."""
        if cp is None:
            return []
        (b, trunc_b), (a, trunc_a) = before, after
        if trunc_b or trunc_a:
            self.note_external(cp, "", "unscanned", tool)
        found: list[tuple[str, str]] = []
        for rel, meta in a.items():
            if rel not in b:
                found.append((rel, "created"))
            elif b[rel] != meta:
                found.append((rel, "modified"))
        found += [(rel, "deleted") for rel in b if rel not in a]
        with self._op():
            tracked = {r[0] for r in self.db.execute("SELECT pkey FROM changes WHERE cp=?", (cp,))}
            noted = []
            for rel, kind in sorted(found):
                if self.key(rel) in tracked:
                    continue
                if len(noted) >= self.MAX_EXTERNALS_PER_CALL:
                    self.note_external(cp, "", "unscanned", tool)
                    break
                self.note_external(cp, rel, kind, tool)
                noted.append({"path": rel, "kind": kind})
            return noted

    @_bajo_cerrojo
    def irreversible_counts(self, cps: list[int] | None = None) -> dict[int, int]:
        """punto → nº de efectos no reversibles anotados (para marcar el turno en la lista)."""
        rows = self.db.execute("SELECT cp, COUNT(*) FROM externals GROUP BY cp").fetchall()
        return {cp: n for cp, n in rows if cps is None or cp in cps}

    def _scope_cps(self, to_cp: int) -> list[int]:
        row = self.db.execute("SELECT conv FROM checkpoints WHERE id=?", (to_cp,)).fetchone()
        if row is None:
            return []
        return [r[0] for r in self.db.execute("SELECT id,conv FROM checkpoints WHERE id>=? AND (conv=? OR conv IN ('undo','rewind')) ORDER BY id", (to_cp, row[0]))
                if r[1] == row[0] or self._origin_of(r[0]) == row[0]]

    def irreversible_in_scope(self, to_cp: int) -> list[dict]:
        """Efectos no reversibles de «volver a to_cp»: los de este punto y los posteriores de la misma conversación."""
        with self._op():
            ids = self._scope_cps(to_cp)
            if not ids:
                return []
            marks = ",".join("?" * len(ids))
            rows = self.db.execute(f"SELECT cp,path,kind,tool FROM externals WHERE cp IN ({marks}) ORDER BY id", ids).fetchall()  # nosec B608 — solo «?» generados
            return [{"cp": c, "path": p, "kind": k, "tool": t} for c, p, k, t in rows]

    def _current(self, rel: str) -> str | None:
        p = self._inside(rel)
        return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None

    def rewind_plan(self, to_cp: int) -> dict:
        """Vista previa (no toca nada): qué archivos se restaurarán o se borrarán, y cuáles chocan con ediciones posteriores."""
        with self._op():
            try:
                first, expected = self._rewind_scope(to_cp)
            except VersionError:
                irr = self.irreversible_in_scope(to_cp)            # CC-03: un turno solo con comandos de shell: nada que restaurar, pero sí que avisar
                if not irr:
                    raise
                return {"files": [], "conflicts": [], "irreversible": irr, "coverage": self.coverage()}
            files, conflicts = [], []
            for k, (path, target) in first.items():
                cur = self._current(path)
                if cur != expected.get(k):
                    conflicts.append(path)
                if cur != target:
                    files.append({"path": path, "action": "delete" if target is None else "restore"})
            return {"files": files, "conflicts": sorted(conflicts), "irreversible": self.irreversible_in_scope(to_cp), "coverage": self.coverage()}

    def rewind(self, to_cp: int, force: bool = False) -> dict:
        """Vuelve al estado de justo ANTES del punto `to_cp`. SIEMPRE crea y fija antes un punto (`pre_cp`) con lo que va a pisar:
        `restore(pre_cp)` lo rehace. Con archivos editados a mano después → no hace nada y devuelve `conflicts` (salvo force)."""
        with self._op():
            first, expected = self._rewind_scope(to_cp)
            conflicts = sorted({path for k, (path, _t) in first.items() if self._current(path) != expected.get(k)})
            if conflicts and not force:
                return {"restored": [], "conflicts": conflicts, "pre_cp": None}
            pre = self.begin("rewind", f"rewind-{to_cp}", f"Antes de volver al punto {to_cp}", origin=self._origin_of(to_cp))
            self.pin(pre)
            done = []
            for _k, (path, target) in first.items():
                cur = self._current(path)
                if cur == target:
                    continue
                if target is None:
                    self.delete(pre, path, "rewind")
                else:
                    self.write(pre, path, self._get(target), "rewind")
                done.append(path)
            return {"restored": done, "conflicts": conflicts, "pre_cp": pre, "irreversible": self.irreversible_in_scope(to_cp)}

    # ── revisión por archivo (CODE-06) ──────────────────────────────────────
    REVIEW_STATES = ("accepted", "rejected", "pending")

    def set_review(self, cp: int, rel: str, state: str) -> None:
        if state not in self.REVIEW_STATES:
            raise VersionError("estado de revisión no válido")
        with self._op():
            k = self.key(rel)
            row = self.db.execute("SELECT path FROM changes WHERE cp=? AND pkey=? ORDER BY id DESC LIMIT 1", (cp, k)).fetchone()
            if row is None:
                raise VersionError("ese archivo no pertenece a ese punto")
            if state == "pending":
                self.db.execute("DELETE FROM reviews WHERE cp=? AND pkey=?", (cp, k))
            else:
                self.db.execute("INSERT OR REPLACE INTO reviews(cp,pkey,path,state,ts) VALUES(?,?,?,?,?)", (cp, k, row[0], state, time.time()))

    @_bajo_cerrojo
    def reviews(self, cp: int) -> dict[str, str]:
        return {r[0]: r[1] for r in self.db.execute("SELECT path,state FROM reviews WHERE cp=? ORDER BY ts", (cp,))}

    # ── revisión por bloque (CODE-06) ───────────────────────────────────────
    @_bajo_cerrojo
    def _turn_versions(self, cp: int, rel: str) -> tuple[bytes, bytes] | str:
        """(antes del turno, después del turno) del archivo, o el MOTIVO por el que no se puede revisar por bloques."""
        rows = self.db.execute("SELECT op,before,after FROM changes WHERE cp=? AND pkey=? ORDER BY id", (cp, self.key(rel))).fetchall()
        if not rows:
            raise VersionError("ese archivo no pertenece a ese punto")
        if any(r[0] == "move" for r in rows):
            return "moved"
        if rows[0][0] == "create" or rows[0][1] is None:
            return "created"
        if rows[-1][2] is None:
            return "deleted"
        return self._get(rows[0][1]), self._get(rows[-1][2])

    @_bajo_cerrojo
    def _hunk_state(self, cp: int, rel: str):
        """(antes, después, bloques, índices rechazados, decisiones{índice: estado}) o un motivo (str) si no se puede por bloques."""
        from app.workspace import hunks as hk
        v = self._turn_versions(cp, rel)
        if isinstance(v, str):
            return v
        before, after = v
        hs = hk.compute(before, after)
        if hs is None:
            return "binary" if hk.is_binary(before) or hk.is_binary(after) else "too_large"
        if not hs:
            return "no_changes"
        ids = {h.index: h.id for h in hs}
        filas = self.db.execute("SELECT hunk,state,hid FROM hunk_reviews WHERE cp=? AND pkey=?", (cp, self.key(rel))).fetchall()
        dec = {i: estado for i, estado, hid in filas if ids.get(i) == hid}      # una decisión de un bloque que ya no es el mismo no vale
        return before, after, hs, {i for i, st in dec.items() if st == "rejected"}, dec

    @staticmethod
    def _file_state(n: int, dec: dict) -> str:
        """pending (nada decidido) · partial (algo decidido, algo no) · accepted / rejected (todos igual) · mixed (todos decididos, resultados distintos)."""
        if not dec:
            return "pending"
        if len(dec) < n:
            return "partial"
        estados = set(dec.values())
        return "accepted" if estados == {"accepted"} else "rejected" if estados == {"rejected"} else "mixed"

    def hunk_view(self, cp: int, rel: str) -> dict:
        """Bloques de un archivo del punto `cp` con su estado, el hash que DEBE tener ahora el archivo (con los rechazados vueltos atrás) y si
        hay conflicto (editado después). `supported: False` + `reason` cuando solo se puede revisar el archivo entero."""
        from app.workspace import hunks as hk
        with self._op():
            st = self._hunk_state(cp, rel)
            if isinstance(st, str):
                return {"supported": False, "reason": st, "hunks": [], "expected": None}
            before, after, hs, rej, dec = st
            expected = hashlib.sha256(hk.render(before, after, hs, rej)).hexdigest()
            desc = hk.describe(before, after, hs)
            for d in desc:
                d["state"] = dec.get(d["index"], "pending")
            return {"supported": True, "reason": None, "hunks": desc, "expected": expected, "state": self._file_state(len(hs), dec)}

    @_bajo_cerrojo
    def _expected_map(self, cp: int, rows: list) -> dict[str, str | None]:
        """Hash esperado por ruta para los archivos con bloques rechazados (el resto usa el `después` registrado)."""
        out: dict[str, str | None] = {}
        for path in {r[0] for r in rows}:
            k = self.key(path)
            if not self.db.execute("SELECT 1 FROM hunk_reviews WHERE cp=? AND pkey=? AND state='rejected' LIMIT 1", (cp, k)).fetchone():
                continue
            v = self.hunk_view(cp, path)
            if v["supported"]:
                out[k] = v["expected"]
        return out

    def review_hunk(self, cp: int, rel: str, hunk_id: str, action: str) -> dict:
        """Acepta (el bloque se queda; si estaba rechazado se vuelve a aplicar) o rechaza (el bloque vuelve a su estado de antes del turno) UN
        bloque de un archivo, sobre el archivo real. Solo actúa si el archivo es EXACTAMENTE lo esperado (después del turno con los bloques ya
        rechazados vueltos atrás): si se editó a mano → {"conflict": True} y no toca nada. Antes de escribir guarda el estado actual en un
        punto de deshacer (`undo_cp`). Devuelve {conflict, changed, undo_cp, state}."""
        from app.workspace import hunks as hk
        if action not in ("accept", "reject"):
            raise VersionError("acción no válida")
        with self._op():
            st = self._hunk_state(cp, rel)
            if isinstance(st, str):
                raise HunkUnsupported(st)
            before, after, hs, rej, dec = st
            h = next((x for x in hs if x.id == hunk_id), None)
            if h is None:
                raise HunkStale("el bloque ya no existe tal como se mostró")
            p = self._inside(rel)
            actual = p.read_bytes() if p.is_file() else None
            if actual != hk.render(before, after, hs, rej):
                return {"conflict": True, "changed": False, "undo_cp": None, "state": self._file_state(len(hs), dec)}
            new_rej = (rej - {h.index}) if action == "accept" else (rej | {h.index})
            undo = None
            if new_rej != rej:
                nuevo = hk.render(before, after, hs, new_rej)
                undo = self.begin("undo", f"hunk-{cp}", f"bloque {h.index + 1} de {rel}", origin=self._origin_of(cp))
                self.write(undo, rel, nuevo, "review")
            dec = {**dec, h.index: "accepted" if action == "accept" else "rejected"}
            self.db.execute("INSERT OR REPLACE INTO hunk_reviews(cp,pkey,hunk,hid,state,ts) VALUES(?,?,?,?,?,?)",
                            (cp, self.key(rel), h.index, h.id, dec[h.index], time.time()))
            estado = self._file_state(len(hs), dec)
            if estado in ("accepted", "rejected"):
                self.set_review(cp, rel, estado)
            else:
                self.db.execute("DELETE FROM reviews WHERE cp=? AND pkey=?", (cp, self.key(rel)))
            return {"conflict": False, "changed": undo is not None, "undo_cp": undo, "state": estado}

    def accept_pending_hunks(self, cp: int, rel: str) -> str | None:
        """«Aceptar archivo» cuando ya hay decisiones por bloque: lo pendiente queda aceptado (lo rechazado sigue rechazado). Devuelve el
        estado del archivo, o None si el archivo no tiene decisiones por bloque (entonces vale el aceptar de siempre)."""
        with self._op():
            st = self._hunk_state(cp, rel)
            if isinstance(st, str) or not st[4]:
                return None
            _b, _a, hs, _rej, dec = st
            for h in hs:
                if h.index not in dec:
                    self.db.execute("INSERT OR REPLACE INTO hunk_reviews(cp,pkey,hunk,hid,state,ts) VALUES(?,?,?,?,?,?)",
                                    (cp, self.key(rel), h.index, h.id, "accepted", time.time()))
                    dec[h.index] = "accepted"
            estado = self._file_state(len(hs), dec)
            if estado in ("accepted", "rejected"):
                self.set_review(cp, rel, estado)
            return estado

    # ── retención ───────────────────────────────────────────────────────────
    def gc(self, keep: int = KEEP_CHECKPOINTS, days: int = KEEP_DAYS, max_bytes: int = MAX_STORE_BYTES) -> dict:
        with self._op():
            cutoff = time.time() - days * 86400
            self.db.execute("DELETE FROM checkpoints WHERE created<? AND pinned=0", (cutoff,))
            self.db.execute("DELETE FROM checkpoints WHERE pinned=0 AND id NOT IN "
                            "(SELECT id FROM checkpoints WHERE pinned=0 ORDER BY id DESC LIMIT ?)", (keep,))
            # tope de tamaño: se quitan los puntos no fijados más antiguos hasta entrar
            while self.size_live() > max_bytes:
                fila = self.db.execute("SELECT MIN(id) FROM checkpoints WHERE pinned=0").fetchone()
                if not fila or fila[0] is None:
                    break
                self.db.execute("DELETE FROM checkpoints WHERE id=?", (fila[0],))
            live = {h for (h,) in self.db.execute("SELECT before FROM changes UNION SELECT after FROM changes") if h}
            freed = n = 0
            for f in (self.dir / "objects").glob("*/*"):
                if f.parent.name + f.name not in live:
                    freed += f.stat().st_size
                    f.unlink()
                    n += 1
            return {"objects_removed": n, "bytes_freed": freed}

    @_bajo_cerrojo
    def size_live(self) -> int:
        live = {h for (h,) in self.db.execute("SELECT before FROM changes UNION SELECT after FROM changes") if h}
        total = 0
        for h in live:
            f = self.dir / "objects" / h[:2] / h[2:]
            if f.exists():
                total += f.stat().st_size
        return total

    def size(self) -> int:
        return sum(f.stat().st_size for f in (self.dir / "objects").glob("*/*"))

    def close(self) -> None:
        """Cierra la conexión; si alguien vuelve a usar el almacén, se reabre sola."""
        with self._lock:
            if self._db is not None:
                try:
                    self._db.close()
                finally:
                    self._db = None


_STORES: "OrderedDict[str, VersionStore]" = OrderedDict()
MAX_ABIERTOS = 16                              # almacenes con conexión abierta a la vez; los menos usados se cierran (se reabren solos)
_STORES_LOCK = threading.Lock()


def _data_dir() -> Path:
    return _paths.data_dir()


def store_for(root: Path) -> VersionStore:
    """Almacén del workspace `root`: <datos>/versions/<hash>/, nunca dentro del proyecto."""
    root = Path(root).resolve()
    clave = f"{_data_dir()}|{root}"
    with _STORES_LOCK:
        st = _STORES.get(clave)
        if st is None:
            h = hashlib.sha1(path_key(str(root)).encode("utf-8"), usedforsecurity=False).hexdigest()[:16]
            st = _STORES[clave] = VersionStore(root, _data_dir() / "versions" / h)
        _STORES.move_to_end(clave)
        abiertos = [k for k, v in _STORES.items() if v._db is not None and k != clave]
        for k in abiertos[: max(0, len(abiertos) + 1 - MAX_ABIERTOS)]:
            _STORES[k].close()
        return st
