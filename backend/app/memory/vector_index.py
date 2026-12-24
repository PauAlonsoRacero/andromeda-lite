"""vector_index.py — `VectorIndex` (8.5): el acceso vectorial queda aislado tras una interfaz con DOS back-ends intercambiables.

· BruteForceIndex: fuerza bruta sobre vectores float32 (NumPy si está instalado; si no, Python puro). Sin dependencias nuevas.
· SqliteVecIndex: adaptador OPCIONAL a `sqlite-vec` (pre-v1 según su README: la API puede cambiar). NO verificado aquí (no instalado);
  versión a fijar al adoptarlo. Si el paquete falta, `make_index("sqlite-vec")` cae a fuerza bruta.
El benchmark de 2.4 decide cuál usar; este módulo solo garantiza que el mismo conjunto de pruebas pasa con ambos.
"""
from __future__ import annotations

import array
import logging
import math
from typing import Protocol

_log = logging.getLogger(__name__)

try:                                     # NumPy es opcional: acelera, no es obligatorio
    import numpy as _np
except Exception:                        # noqa: BLE001
    _np = None


class VectorIndex(Protocol):
    def add(self, key: str, vec: list[float]) -> None: ...
    def remove(self, key: str) -> None: ...
    def search(self, vec: list[float], k: int = 5, min_similarity: float = 0.0) -> list[tuple[str, float]]: ...
    def __len__(self) -> int: ...


def _norm(v):
    n = math.sqrt(sum(x * x for x in v))
    return [x / n for x in v] if n else list(v)


def _prepare(vec, dim: int) -> list[float]:
    """Valida y normaliza ANTES de tocar el índice (N3-027): dimensión, tipos numéricos y finitud, igual en todos los
    back-ends. ValueError/TypeError aquí significan que el índice no se ha modificado."""
    vals = [float(x) for x in vec]
    if len(vals) != dim:
        raise ValueError(f"dimensión {len(vals)} ≠ {dim}")
    if not all(math.isfinite(x) for x in vals):
        raise ValueError("el vector contiene NaN o infinitos")
    return _norm(vals)


class BruteForceIndex:
    name = "bruteforce"
    fallback_reason: str | None = None     # make_index lo rellena si esto es la reserva de otro back-end

    def __init__(self, dim: int, use_numpy: bool | None = None):
        self.dim = dim
        self._np = (_np is not None) if use_numpy is None else (use_numpy and _np is not None)
        self._keys: list[str] = []
        self._rows: list = []            # float32 normalizados
        self._mat = None                 # matriz en caché (NumPy)

    def add(self, key: str, vec: list[float]) -> None:
        n = _prepare(vec, self.dim)                       # si falla, el vector anterior de `key` sigue intacto
        row = _np.asarray(n, dtype=_np.float32) if self._np else array.array("f", n)
        if key in self._keys:
            self._rows[self._keys.index(key)] = row       # reemplazo en el sitio: sin ventana en la que la clave no exista
        else:
            self._keys.append(key)
            self._rows.append(row)
        self._mat = None

    def remove(self, key: str) -> None:
        if key in self._keys:
            i = self._keys.index(key)
            del self._keys[i]
            del self._rows[i]
            self._mat = None

    def __len__(self) -> int:
        return len(self._keys)

    def search(self, vec: list[float], k: int = 5, min_similarity: float = 0.0) -> list[tuple[str, float]]:
        q = _prepare(vec, self.dim)                       # misma validación con índice vacío o lleno
        if k <= 0 or not self._keys:
            return []
        if self._np:
            if self._mat is None:
                self._mat = _np.vstack(self._rows)
            sims = (self._mat @ _np.asarray(q, dtype=_np.float32)).tolist()
        else:
            sims = [sum(a * b for a, b in zip(r, q, strict=True)) for r in self._rows]
        order = sorted(range(len(sims)), key=lambda i: (-sims[i], self._keys[i]))        # desempate estable por clave
        return [(self._keys[i], float(sims[i])) for i in order[:k] if sims[i] >= min_similarity]


class SqliteVecIndex:
    """Adaptador a sqlite-vec. SIN VERIFICAR: escrito de la API publicada, nunca ejecutado aquí."""
    name = "sqlite-vec"

    def __init__(self, dim: int, path: str = ":memory:"):
        import sqlite_vec                                         # type: ignore[import-not-found]
        self.dim = dim
        from ..core.db import open_db
        self._c = open_db(path)
        self._c.enable_load_extension(True)
        sqlite_vec.load(self._c)
        self._c.execute(f"CREATE VIRTUAL TABLE IF NOT EXISTS v USING vec0(emb float[{dim}] distance_metric=cosine)")
        self._c.execute("CREATE TABLE IF NOT EXISTS k(rowid INTEGER PRIMARY KEY, key TEXT UNIQUE)")

    def add(self, key, vec):
        import sqlite_vec
        blob = sqlite_vec.serialize_float32(_prepare(vec, self.dim))      # validar/serializar antes de abrir la transacción
        with self._c:                                                    # UNA transacción: commit si todo va bien, rollback si algo falla
            r = self._c.execute("SELECT rowid FROM k WHERE key=?", (key,)).fetchone()
            if r:
                rowid = r[0]
                self._c.execute("DELETE FROM v WHERE rowid=?", (rowid,))
            else:
                rowid = self._c.execute("INSERT INTO k(key) VALUES(?)", (key,)).lastrowid
            self._c.execute("INSERT INTO v(rowid, emb) VALUES(?, ?)", (rowid, blob))

    def remove(self, key):
        with self._c:
            r = self._c.execute("SELECT rowid FROM k WHERE key=?", (key,)).fetchone()
            if r:
                self._c.execute("DELETE FROM v WHERE rowid=?", (r[0],))
                self._c.execute("DELETE FROM k WHERE rowid=?", (r[0],))

    def __len__(self):
        return self._c.execute("SELECT COUNT(*) FROM k").fetchone()[0]

    def search(self, vec, k=5, min_similarity=0.0):
        import sqlite_vec
        q = _prepare(vec, self.dim)
        if k <= 0:
            return []
        rows = self._c.execute("SELECT k.key, v.distance FROM v JOIN k ON k.rowid=v.rowid WHERE v.emb MATCH ? AND k=? ORDER BY v.distance",
                               (sqlite_vec.serialize_float32(q), k)).fetchall()
        return [(key, 1.0 - d) for key, d in rows if 1.0 - d >= min_similarity]


def make_index(dim: int, backend: str = "bruteforce", **kw) -> VectorIndex:
    if backend == "sqlite-vec":
        try:
            return SqliteVecIndex(dim, **kw)
        except Exception as exc:                                  # noqa: BLE001 — pre-v1 / no instalado: reserva segura
            _log.warning("vector_index: sqlite-vec no disponible (%s: %s); se usa fuerza bruta", type(exc).__name__, exc)
            ix = BruteForceIndex(dim)
            ix.fallback_reason = f"sqlite-vec: {type(exc).__name__}: {exc}"
            return ix
    return BruteForceIndex(dim)


# ── AND-15: barrido de TTL ───────────────────────────────────────────────────────────────────────────────────
# La lectura ya ignora lo caducado (`expires_at`), pero hasta ahora nadie lo BORRABA: el texto y su vector seguían en disco.
# `purge_expired` lo elimina con la misma ruta que «olvidar» (`store.delete`: fila, evidencias, vector en la propia fila y en el
# índice paralelo, derivados y copia interna). Quien la llame (arranque, tarea periódica, consolidación) decide cuándo; aquí no hay
# temporizador ni valor por defecto de frecuencia.
async def purge_expired(store, now: float | None = None) -> int:
    """Borra del almacén los hechos con `expires_at` <= ahora (UTC) junto con su vector. Devuelve cuántos. Nunca lanza por una fila."""
    import asyncio
    import time

    iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() if now is None else now))

    def _ids() -> list[str]:
        with store._lock:                                          # noqa: SLF001 — mismo módulo de memoria
            return [r["id"] for r in store._db().execute(      # noqa: SLF001
                "SELECT id FROM memories WHERE expires_at IS NOT NULL AND expires_at<>'' AND expires_at<=?", (iso,)).fetchall()]
    n = 0
    borrados: list[str] = []
    ids = await asyncio.to_thread(_ids)
    if ids:
        await asyncio.to_thread(_secure_delete, store, True)         # R11: lo borrado se sobrescribe con ceros (no queda en páginas libres ni en la copia)
    try:
        for mid in ids:
            try:
                if await store.delete(mid, by="ttl", _backup=False):
                    n += 1
                    borrados.append(mid)
            except Exception:                                      # noqa: BLE001 — una fila rota no detiene el barrido
                _log.warning("purge_expired: no se pudo borrar %s", mid, exc_info=True)
        if borrados:
            await asyncio.to_thread(store._forget_log, borrados)    # noqa: SLF001 — como `purge()`: el texto no queda en memory_log (deshacer)
        if ids:
            await asyncio.to_thread(_compact, store)                # R11: checkpoint del WAL + VACUUM solo si hay muchas páginas libres
    finally:
        if ids:                                                    # también si se cancela: secure_delete no debe quedar activado
            await asyncio.shield(asyncio.to_thread(_secure_delete, store, False))
    if n:
        await asyncio.to_thread(store.maybe_backup, True)           # una sola copia al final; reemplaza (rota) la anterior, que aún tenía el texto
    return n


VACUUM_FREE_RATIO = 0.25          # VACUUM solo si más de este tramo de la base son páginas libres (acota el coste: sin tiempo fijo)


def _secure_delete(store, on: bool) -> None:
    with store._lock:                                              # noqa: SLF001
        try:
            store._db().execute(f"PRAGMA secure_delete={'ON' if on else 'OFF'}")   # noqa: SLF001
        except Exception:                                          # noqa: BLE001
            _log.debug("secure_delete no aplicado", exc_info=True)


def _compact(store) -> None:
    with store._lock:                                              # noqa: SLF001
        try:
            c = store._db()                                        # noqa: SLF001
            c.commit()
            c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            libres, total = c.execute("PRAGMA freelist_count").fetchone()[0], c.execute("PRAGMA page_count").fetchone()[0]
            if total and libres / total > VACUUM_FREE_RATIO:
                c.execute("VACUUM")
                c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except Exception:                                          # noqa: BLE001 — compactar es un extra: nunca rompe la purga
            _log.debug("compactación tras la purga falló", exc_info=True)


# AND-15: purga programada de lo caducado. Una pasada al arrancar (con retardo, para no competir con el arranque) y luego
# una al día, siempre en una tarea de fondo (core/periodic), nunca en el hilo de la petición. Solo borra filas con
# `expires_at` explícito ya vencido (ver `purge_expired`). Su coste sale en `periodic.stats()["purga_caducados"]`.
PURGE_TASK = "purga_caducados"
PURGE_STARTUP_DELAY_S = 300.0
PURGE_EVERY_S = 86400.0


async def purge_loop(app, *, startup_delay_s: float | None = None, every_s: float | None = None,
                     max_daily_runs: int | None = None, sleep=None) -> None:
    """Bucle de fondo: espera el retardo, purga una vez y después repite cada `every_s` (por defecto, 1 día)."""
    import asyncio

    from app.core.periodic import run_every

    async def _tick() -> int:
        store = getattr(app.state, "memory_store", None)
        return await purge_expired(store) if store is not None else 0

    kw = {"sleep": sleep} if sleep is not None else {}
    await run_every(PURGE_TASK, PURGE_STARTUP_DELAY_S if startup_delay_s is None else startup_delay_s, _tick,
                    pause_when_idle_s=0, max_runs=1, **kw)
    t = asyncio.current_task()
    if t is not None and t.cancelling():                  # run_every se traga la cancelación: sin esto el cierre se colgaba
        raise asyncio.CancelledError
    await run_every(PURGE_TASK, PURGE_EVERY_S if every_s is None else every_s, _tick, pause_when_idle_s=0,
                    max_runs=max_daily_runs, **kw)


def start_purge_task(app):
    """Crea (y devuelve) la tarea de fondo de la purga. Llamar una vez al arrancar la app, fuera de los tests."""
    import asyncio
    return asyncio.create_task(purge_loop(app))
