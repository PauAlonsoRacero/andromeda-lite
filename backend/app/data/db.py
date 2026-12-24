"""db.py — apertura común de bases SQLite (F41).

Todas las bases de Andromeda se abren con esta función: WAL (lectores y un
escritor a la vez), `busy_timeout` (esperar en vez de fallar con «database is
locked» cuando hay trabajo en segundo plano: embeddings, copia, extractor) y
`foreign_keys`. El resto del código NO debe llamar a `sqlite3.connect`.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

BUSY_TIMEOUT_MS = 10_000


def open_db(path: str | Path, *, timeout: float = BUSY_TIMEOUT_MS / 1000, wal: bool = True,
            check_same_thread: bool = True, factory: type[sqlite3.Connection] | None = None) -> sqlite3.Connection:
    """Abre (y crea si falta) una base SQLite con la configuración común."""
    ruta = str(path)
    if ruta != ":memory:":
        Path(ruta).parent.mkdir(parents=True, exist_ok=True)
    extra = {"factory": factory} if factory is not None else {}      # subclase de Connection (p. ej. que cierre al salir del `with`)
    conn = sqlite3.connect(ruta, timeout=timeout, check_same_thread=check_same_thread, **extra)  # open_db-ok
    try:
        conn.execute(f"PRAGMA busy_timeout={int(timeout * 1000)}")
        conn.execute("PRAGMA foreign_keys=ON")
        if wal and ruta != ":memory:":
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")      # seguro con WAL; menos fsync
    except BaseException:
        conn.close()
        raise
    return conn


def open_read_only(path: str | Path) -> sqlite3.Connection:
    """Abre un archivo SQLite existente sin crearlo ni permitir modificaciones."""
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    return sqlite3.connect(uri, uri=True, timeout=BUSY_TIMEOUT_MS / 1000)  # open_db-ok


def table_storage_bytes(conn: sqlite3.Connection, names: tuple[str, ...]) -> int | None:
    """Bytes de las tablas y sus índices, según la extensión dbstat; sin ella, las del archivo entero."""
    placeholders = ",".join("?" for _ in names)
    try:
        row = conn.execute(
            "SELECT COALESCE(SUM(pgsize), 0) FROM dbstat WHERE name IN ("  # nosec B608 - solo se interpolan «?»
            f"SELECT name FROM sqlite_master WHERE tbl_name IN ({placeholders}))", names,
        ).fetchone()
    except sqlite3.OperationalError as exc:
        if "no such table: dbstat" not in str(exc):
            raise
        # El SQLite de Python para Windows no trae dbstat: páginas en uso de todo el archivo
        paginas, libres, tam = (conn.execute(f"PRAGMA {p}").fetchone()[0] for p in ("page_count", "freelist_count", "page_size"))
        return (paginas - libres) * tam
    return int(row[0])
