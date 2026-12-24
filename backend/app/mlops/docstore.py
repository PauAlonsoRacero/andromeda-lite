"""mlops/docstore.py — almacén de documentos JSON sobre SQLite con transacciones (ENV-MLOPS-01).

Sustituye al «leer JSON → modificar → escribir JSON» de ab_testing, registry, feedback y quality_history. Antes el candado era
un `threading.Lock` de módulo: dos PROCESOS (la app y la CLI, o dos ventanas) pisaban cada actualización del otro. Ahora cada
modificación es una transacción `BEGIN IMMEDIATE` (SQLite serializa a los escritores entre procesos; WAL deja leer sin bloquear).

Compatibilidad: el constructor recibe la ruta del JSON de siempre (`model_registry.json`); la base es `model_registry.db` al
lado. Al abrir por primera vez, si la base está vacía y existe el JSON, se IMPORTA (un JSON dañado se aparta con
`read_json_or`) y el original se renombra a `<nombre>.json.migrated` (nunca se borra: es la copia de seguridad).
Una base SQLite dañada se aparta como `<nombre>.db.corrupt-<epoch>` y se empieza limpio (se avisa en el log).
"""
from __future__ import annotations

import contextlib
import copy
import json
import logging
import os
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

from app.core.db import open_db

log = logging.getLogger("andromeda.mlops.docstore")

_SCHEMA = "CREATE TABLE IF NOT EXISTS docs (name TEXT PRIMARY KEY, body TEXT NOT NULL, updated REAL NOT NULL)"
_NAME = "main"


class DocStore:
    def __init__(self, legacy_json: str | Path, default: Callable[[], dict]):
        self.legacy = Path(legacy_json)
        self.path = self.legacy.with_suffix(".db")
        self._default = default
        self._mu = threading.RLock()
        self._ready = False

    # ── conexión ───────────────────────────────────────────────────────────────
    def _open(self) -> sqlite3.Connection:
        conn = open_db(self.path, check_same_thread=False)
        conn.isolation_level = None                      # transacciones explícitas
        return conn

    def _ensure(self) -> None:
        if self._ready:
            return
        with self._mu:
            if self._ready:
                return
            try:
                conn = self._open()
                conn.execute(_SCHEMA)
                conn.execute("SELECT count(*) FROM docs").fetchone()
            except sqlite3.DatabaseError:
                with contextlib.suppress(Exception):
                    conn.close()
                self._quarantine_db()
                conn = self._open()
                conn.execute(_SCHEMA)
            try:
                self._import_legacy(conn)
            finally:
                conn.close()
            self._ready = True

    def _quarantine_db(self) -> None:
        destino = self.path.with_name(f"{self.path.name}.corrupt-{int(time.time())}")
        for suf in ("", "-wal", "-shm"):
            with contextlib.suppress(OSError):
                os.replace(str(self.path) + suf, str(destino) + suf)
        log.warning("%s estaba dañada: apartada como %s", self.path.name, destino.name)

    def _import_legacy(self, conn: sqlite3.Connection) -> None:
        if conn.execute("SELECT 1 FROM docs WHERE name=?", (_NAME,)).fetchone() or not self.legacy.exists():
            return
        from app.platform_support.fsutil import read_json_or
        data = read_json_or(self.legacy, None)           # si estaba corrupto lo aparta y devuelve None
        if isinstance(data, dict):
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute("INSERT OR IGNORE INTO docs VALUES (?,?,?)", (_NAME, json.dumps(data, ensure_ascii=False), time.time()))
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            with contextlib.suppress(OSError):
                os.replace(self.legacy, self.legacy.with_name(self.legacy.name + ".migrated"))
            log.info("%s migrado a SQLite", self.legacy.name)

    @staticmethod
    def _parse(body: str | None, default: Callable[[], dict]) -> dict:
        if body is None:
            return default()
        try:
            d = json.loads(body)
        except ValueError:
            return default()
        return d if isinstance(d, dict) else default()

    # ── API ────────────────────────────────────────────────────────────────────
    def read(self) -> dict:
        self._ensure()
        conn = self._open()
        try:
            row = conn.execute("SELECT body FROM docs WHERE name=?", (_NAME,)).fetchone()
        finally:
            conn.close()
        return self._parse(row[0] if row else None, self._default)

    @contextlib.contextmanager
    def tx(self) -> Iterator[dict]:
        """Leer → modificar → guardar de forma atómica entre hilos Y procesos. Si el bloque lanza, no se guarda nada."""
        self._ensure()
        with self._mu:
            conn = self._open()
            try:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    row = conn.execute("SELECT body FROM docs WHERE name=?", (_NAME,)).fetchone()
                    data = self._parse(row[0] if row else None, self._default)
                    antes = copy.deepcopy(data)
                    yield data
                    if data != antes or row is None:
                        conn.execute("INSERT OR REPLACE INTO docs VALUES (?,?,?)",
                                     (_NAME, json.dumps(data, ensure_ascii=False), time.time()))
                    conn.execute("COMMIT")
                except BaseException:
                    with contextlib.suppress(sqlite3.Error):
                        conn.execute("ROLLBACK")
                    raise
            finally:
                conn.close()

    def replace(self, data: dict) -> None:
        """Sustituye el documento entero (pruebas y restauraciones); dentro de una transacción como el resto."""
        with self.tx() as d:
            d.clear()
            d.update(data)
