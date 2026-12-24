"""runner.py — migraciones numeradas, idempotentes y con copia previa (F60).

Contrato:
  · La versión del esquema de cada base vive en `PRAGMA user_version`.
  · `run_migrations(db, migraciones, backup_root)` aplica en orden las pendientes.
    Antes de tocar nada hace una copia con `Connection.backup()` en
    `backup_root/<fecha>-v<N>/<nombre>.db`.
  · Cada migración corre en su transacción. Si CUALQUIERA falla, la base se
    restaura desde la copia (queda exactamente como estaba), se devuelve
    `ok=False, read_only=True` y la app arranca en modo lectura con un aviso.
  · Una base con versión MÁS NUEVA que la que conoce esta app no se toca.
  · Los trabajos largos (re-embeber, indexar chats) usan `ResumableJob`: avanzan
    por lotes, guardan el progreso y se reanudan tras un reinicio.
"""
from __future__ import annotations

import datetime as _dt
import logging
import os
import shutil
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from app.core.db import open_db

logger = logging.getLogger("andromeda.migrations")


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    fn: Callable[[sqlite3.Connection], None]


@dataclass
class MigrationResult:
    ok: bool = True
    from_version: int = 0
    to_version: int = 0
    applied: list[int] = field(default_factory=list)
    backup_path: Path | None = None
    read_only: bool = False
    error: str = ""


def _user_version(path: Path) -> int:
    conn = sqlite3.connect(str(path))  # open_db-ok
    try:
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


def _backup(db: Path, backup_root: Path, version: int) -> Path:
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    carpeta = Path(backup_root) / f"{stamp}-v{version}"
    carpeta.mkdir(parents=True, exist_ok=True)
    destino = carpeta / db.name
    src = sqlite3.connect(str(db))  # open_db-ok
    try:
        dst = sqlite3.connect(str(destino))  # open_db-ok
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    return destino


def _restore(backup: Path, db: Path) -> None:
    for sufijo in ("-wal", "-shm"):
        try:
            os.unlink(str(db) + sufijo)
        except OSError:
            pass
    src = sqlite3.connect(str(backup))  # open_db-ok
    try:
        dst = sqlite3.connect(str(db))  # open_db-ok
        try:
            src.backup(dst)               # sobrescribe el contenido completo de db
        finally:
            dst.close()
    finally:
        src.close()


def run_migrations(db_path: str | Path, migrations: list[Migration], *, backup_root: str | Path) -> MigrationResult:
    versiones = [m.version for m in migrations]
    if versiones != sorted(set(versiones)):
        raise ValueError("las migraciones deben tener versiones únicas y en orden ascendente")

    db = Path(db_path)
    res = MigrationResult()
    objetivo = versiones[-1] if versiones else 0
    existia = db.exists() and db.stat().st_size > 0
    try:
        actual = _user_version(db) if existia else 0
    except sqlite3.DatabaseError as exc:      # QA-10: base ilegible → modo lectura, el archivo NO se toca y el arranque sigue
        res.ok, res.read_only = False, True
        res.error = f"{db.name} no se puede leer ({exc}). No se modifica; restaura una copia desde Ajustes."
        logger.error(res.error)
        return res
    res.from_version = res.to_version = actual

    if actual > objetivo:
        res.ok, res.read_only = False, True
        res.error = (f"{db.name} tiene el esquema v{actual}, más nueva que la que conoce esta "
                     f"versión (v{objetivo}). No se modifica; actualiza Andromeda.")
        logger.error(res.error)
        return res

    pendientes = [m for m in migrations if m.version > actual]
    if not pendientes:
        return res

    # Copia previa solo si hay datos que proteger (una base nueva no tiene qué perder).
    if existia:
        res.backup_path = _backup(db, Path(backup_root), actual)

    conn = open_db(db)
    conn.isolation_level = None            # transacciones manuales
    try:
        for m in pendientes:
            conn.execute("BEGIN IMMEDIATE")
            try:
                m.fn(conn)
                conn.execute(f"PRAGMA user_version={int(m.version)}")
                conn.execute("COMMIT")
            except Exception as exc:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise _MigrationFailed(m, exc) from exc
            res.applied.append(m.version)
            res.to_version = m.version
            logger.info("migración %s v%d (%s) aplicada", db.name, m.version, m.name)
    except _MigrationFailed as fail:
        conn.close()
        conn = None
        res.ok, res.read_only = False, True
        res.error = f"migración {fail.m.version} ({fail.m.name}) de {db.name} falló: {fail.exc}"
        logger.error(res.error)
        if res.backup_path:
            _restore(res.backup_path, db)
        else:                               # base nueva: no había nada que conservar
            for sufijo in ("", "-wal", "-shm"):
                try:
                    os.unlink(str(db) + sufijo)
                except OSError:
                    pass
        res.applied, res.to_version = [], res.from_version
    finally:
        if conn is not None:
            conn.close()
    return res


class _MigrationFailed(Exception):
    def __init__(self, m: Migration, exc: Exception):
        self.m, self.exc = m, exc
        super().__init__(str(exc))


class ResumableJob:
    """Trabajo por lotes que guarda su progreso y se reanuda tras un reinicio.

    `step(conn, batch) -> bool` procesa hasta `batch` elementos y devuelve True
    cuando ya no queda nada. El estado va en la tabla `_jobs` de la propia base.
    """

    def __init__(self, db_path: str | Path, name: str, step: Callable[[sqlite3.Connection, int], bool],
                 *, batch: int = 200):
        self.db_path, self.name, self.step, self.batch = Path(db_path), name, step, batch
        conn = open_db(self.db_path)
        try:
            conn.execute("CREATE TABLE IF NOT EXISTS _jobs(name TEXT PRIMARY KEY, done INTEGER NOT NULL DEFAULT 0,"
                         " batches INTEGER NOT NULL DEFAULT 0, updated TEXT)")
            conn.execute("INSERT OR IGNORE INTO _jobs(name) VALUES (?)", (name,))
            conn.commit()
        finally:
            conn.close()

    def is_done(self) -> bool:
        conn = open_db(self.db_path)
        try:
            return bool(conn.execute("SELECT done FROM _jobs WHERE name=?", (self.name,)).fetchone()[0])
        finally:
            conn.close()

    def run(self, max_batches: int | None = None) -> bool:
        """Ejecuta lotes hasta terminar o hasta `max_batches`. True si el trabajo terminó."""
        if self.is_done():
            return True
        hechos = 0
        while max_batches is None or hechos < max_batches:
            conn = open_db(self.db_path)
            try:
                conn.execute("BEGIN IMMEDIATE")
                terminado = self.step(conn, self.batch)
                conn.execute("UPDATE _jobs SET batches=batches+1, done=?, updated=? WHERE name=?",
                             (1 if terminado else 0, _dt.datetime.now().isoformat(), self.name))
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
            hechos += 1
            if terminado:
                return True
        return False
