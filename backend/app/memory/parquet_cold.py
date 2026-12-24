"""parquet_cold.py — capa fría de la memoria (1.2, HF121-20).

Qué se archiva: SOLO los vectores de recuerdos SUSTITUIDOS hace más de `COLD_DAYS`. El texto, la vigencia, la fuente y el
resto de columnas siguen en `memory.db`, así que buscar por palabras, exportar, borrar, copiar o deshacer no dependen de
Parquet. Si la carpeta fría se pierde, lo único que falta es la búsqueda por significado en el histórico sustituido.

Dónde: `memory_cold/AAAA-MM.parquet` (mes en que se sustituyó), Zstd nivel 6, vector en int8 con escala propia.
Cuándo se lee: solo con `include_history`, y solo los meses de las filas que lo necesitan.
Motor: duckdb, que es un extra opcional. Sin él no se mueve nada y se dice.
"""
from __future__ import annotations

import hashlib
import importlib.util
import os
import re
import sqlite3
import time
from array import array
from collections.abc import Iterable
from pathlib import Path

ZSTD_LEVEL = 6
_PART = re.compile(r"^\d{4}-\d{2}$")
_COLD_WHERE = ("valid_until IS NOT NULL AND valid_until<>'' AND COALESCE(belief,'')<>'rejected' "
               "AND COALESCE(evidence_kind,'')<>'revoked'")
_COLUMNS = "id, huella, dim, escala, vec"


class ColdUnavailable(RuntimeError):
    """Falta duckdb: la capa fría no se puede escribir ni leer en esta instalación."""


def available() -> bool:
    return importlib.util.find_spec("duckdb") is not None


def cold_dir(db_path: str | Path) -> Path:
    return Path(db_path).parent / "memory_cold"


def fingerprint(text: str) -> str:
    """Une el vector con el texto del que salió: si el recuerdo se reescribe, el vector archivado deja de valer."""
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:16]


def quantize(vec: Iterable[float]) -> tuple[bytes, float]:
    """float32 → int8 con escala por vector (error máximo por componente: escala / 2)."""
    v = list(vec)
    escala = max((abs(x) for x in v), default=0.0) / 127 or 1.0
    return array("b", (max(-127, min(127, round(x / escala))) for x in v)).tobytes(), escala


def dequantize(blob: bytes, escala: float) -> list[float]:
    v = [x * escala for x in array("b", blob)]
    norma = sum(x * x for x in v) ** 0.5
    return [x / norma for x in v] if norma else v


def _connect():
    if not available():
        raise ColdUnavailable("falta el paquete opcional «duckdb»")
    import duckdb
    return duckdb.connect(":memory:", config={"autoinstall_known_extensions": False, "autoload_known_extensions": False, "threads": 1})


def _partitions(folder: Path) -> list[Path]:
    return sorted(p for p in folder.glob("*.parquet") if _PART.match(p.stem)) if folder.is_dir() else []


def _read(con, path: Path) -> list[tuple]:
    try:
        return con.execute(f"SELECT {_COLUMNS} FROM read_parquet(?)", [str(path)]).fetchall()   # noqa: S608  # nosec B608 - columnas fijas
    except Exception as exc:                                    # duckdb.Error no deriva de OSError
        raise OSError(f"no se puede leer {path.name}: {type(exc).__name__}") from exc


def _write(con, path: Path, rows: list[tuple]) -> None:
    """Partición entera a un temporal y `os.replace`: un corte a mitad deja la anterior intacta."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    destino = str(tmp).replace("'", "''")
    con.execute("CREATE OR REPLACE TEMP TABLE frio (id VARCHAR, huella VARCHAR, dim INTEGER, escala DOUBLE, vec BLOB)")
    con.executemany("INSERT INTO frio VALUES (?,?,?,?,?)", rows)
    try:
        con.execute(f"COPY (SELECT {_COLUMNS} FROM frio ORDER BY id) TO '{destino}' "   # noqa: S608  # nosec B608 - ruta propia escapada
                    f"(FORMAT parquet, COMPRESSION zstd, COMPRESSION_LEVEL {ZSTD_LEVEL})")
        if os.name == "posix":
            os.chmod(tmp, 0o600)
        with open(tmp, "rb+") as f:                             # el vector se borra de SQLite después: que esto ya esté en el disco
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def _month(valid_until: str) -> str:
    return valid_until[:7] if _PART.match(valid_until[:7]) else ""


def _db_bytes(db_path: Path) -> int:
    return sum(p.stat().st_size for p in (db_path, Path(f"{db_path}-wal")) if p.exists())


def compact(store, *, days: int, dry_run: bool = False, now: float | None = None) -> dict:
    """Archiva los vectores sustituidos hace más de `days` días. Orden: escribir Parquet, releerlo y solo entonces vaciar
    la columna en SQLite; si algo falla antes, no se ha tocado nada."""
    from app.memory import embeddings as emb
    db_path, folder = Path(store.db_path), cold_dir(store.db_path)
    corte = _iso((time.time() if now is None else now) - max(1, int(days)) * 86400)
    with store._lock:
        c = store._db()
        filas = [f for f in c.execute(
            f"SELECT id, content, valid_until, vec FROM memories WHERE {_COLD_WHERE} AND vec IS NOT NULL AND valid_until<?",   # noqa: S608  # nosec B608 - condición fija
            (corte,)).fetchall() if _month(f["valid_until"])]
        res = {"available": available(), "dry_run": dry_run, "days": max(1, int(days)), "rows": len(filas),
               "vector_bytes": sum(len(f["vec"]) for f in filas), "partitions": sorted({_month(f["valid_until"]) for f in filas}),
               "db_bytes_before": _db_bytes(db_path)}
        if dry_run or not filas:
            return res
        con = _connect()
        try:
            for mes in res["partitions"]:
                path = folder / f"{mes}.parquet"
                nuevas = {}
                for f in filas:
                    if _month(f["valid_until"]) == mes:
                        vec = emb.unpack(f["vec"])
                        if vec is None:                          # vector dañado: se queda donde está
                            continue
                        nuevas[f["id"]] = (f["id"], fingerprint(f["content"]), len(vec), *reversed(quantize(vec)))
                viejas = {r[0]: r for r in _read(con, path)} if path.exists() else {}
                _write(con, path, list({**viejas, **nuevas}.values()))
                escritas = {r[0]: r for r in _read(con, path)}
                if any(escritas.get(i) != r for i, r in nuevas.items()):
                    raise OSError(f"la partición {mes} no se leyó igual que se escribió")
                c.executemany("UPDATE memories SET vec=NULL WHERE id=?", [(i,) for i in nuevas])
                c.commit()
        finally:
            con.close()
        store._touch()
        c.execute("VACUUM")                                     # sin él, SQLite reutiliza las páginas pero el archivo no encoge
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        res["db_bytes_after"] = _db_bytes(db_path)
        res["cold_bytes"] = stats(store.db_path)["bytes"]
    return res


def load_vectors(db_path: str | Path, wanted: dict[str, tuple[str, str]]) -> dict[str, list[float]]:
    """Vectores archivados de `wanted` = {id: (valid_until, texto)}. Abre solo las particiones de esos meses."""
    folder = cold_dir(db_path)
    paths = [p for p in _partitions(folder) if p.stem in {_month(v) for v, _ in wanted.values()}]
    if not paths or not available():
        return {}
    out = {}
    con = _connect()
    try:
        for path in paths:
            try:
                filas = _read(con, path)
            except OSError:                                     # una partición dañada no deja sin las demás
                continue
            for mid, huella, _dim, escala, vec in filas:
                if mid in wanted and huella == fingerprint(wanted[mid][1]):
                    out[mid] = dequantize(vec, escala)
    finally:
        con.close()
    return out


def prune(store, *, deleted: bool = True) -> int:
    """Quita de Parquet los vectores cuyo recuerdo ya no está, se reescribió o volvió a estar vigente. Devuelve cuántos.
    Sin duckdb no se puede reescribir una partición. Si se llama porque se ha borrado algo, se borran enteras: lo olvidado no
    se queda en el disco, a cambio de perder la búsqueda por significado en el histórico. Al arrancar (`deleted=False`) se dejan."""
    paths = _partitions(cold_dir(store.db_path))
    if not paths or (not deleted and not available()):
        return 0
    with store._lock:
        vivos = {f["id"]: fingerprint(f["content"]) for f in store._db().execute(
            f"SELECT id, content FROM memories WHERE {_COLD_WHERE} AND vec IS NULL").fetchall()}   # noqa: S608  # nosec B608 - condición fija
        if not vivos or not available():
            for path in paths:
                path.unlink(missing_ok=True)
            return len(paths)
        quitados = 0
        con = _connect()
        try:
            for path in paths:
                try:
                    filas = _read(con, path)
                except OSError:                                 # partición dañada: no sirve y puede guardar algo borrado
                    path.unlink(missing_ok=True)
                    quitados += 1
                    continue
                quedan = [r for r in filas if vivos.get(r[0]) == r[1]]
                quitados += len(filas) - len(quedan)
                if not quedan:
                    path.unlink(missing_ok=True)
                elif len(quedan) < len(filas):
                    _write(con, path, quedan)
        finally:
            con.close()
        return quitados


def stats(db_path: str | Path) -> dict:
    paths = _partitions(cold_dir(db_path))
    return {"available": available(), "partitions": len(paths), "bytes": sum(p.stat().st_size for p in paths)}


def fill(rows: list, db_path: str | Path) -> list:
    """Completa el vector de las filas del histórico que lo tienen archivado."""
    faltan = {r.id: (r.valid_until, r.content) for r in rows if r.vec is None and r.scheme}
    if faltan:
        try:
            frios = load_vectors(db_path, faltan)
        except (OSError, sqlite3.Error, ColdUnavailable):
            frios = {}
        from app.memory import embeddings as emb
        for r in rows:
            if r.id in frios:
                r.vec = emb.unpack(emb.pack(frios[r.id]))
    return rows
