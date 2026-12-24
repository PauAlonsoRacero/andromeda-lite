"""
memory/store.py — memoria semántica persistente de Andromeda (v1.2).

Qué guarda: HECHOS breves (no turnos completos) con su fuente, fecha y vigencia:
  · preferencias y datos del usuario, resultados que merece la pena recordar, notas explícitas.

Cómo funciona:
  1. Cada hecho se guarda con un vector float32 (BLOB) calculado por lotes con `/api/embed` y el esquema
     «modelo|dimensión|prefijos». Sin modelo de embeddings el hecho se guarda igual y se encuentra por palabras.
  2. Al guardar se compara con los 5 más parecidos: nuevo · duplicado (se descarta) · actualiza a otro (el viejo
     queda con `valid_until` y fuera del ranking). Nada se borra en silencio: todo queda en `memory_log`
     y se puede deshacer.
  3. Al buscar se fusionan DOS listas por posición (coseno y BM25) con reciprocal rank fusion, con un prior
     pequeño por antigüedad e importancia, expansión temporal de la consulta y umbral de abstención.
  4. La base es SQLite con WAL (`core.db.open_db`), migraciones numeradas con copia previa, una sola conexión
     reutilizada, trabajo pesado fuera del bucle de eventos (`asyncio.to_thread`) y copia de seguridad con
     `Connection.backup()` limitada en el tiempo (no tras cada guardado).

Búsqueda exacta (fuerza bruta) sobre vectores en memoria: suficiente hasta decenas de miles de recuerdos
(§4.17-8). No hay índice aproximado.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import sqlite3
import threading
import time
import uuid
from pathlib import Path

from app.core.db import open_db
from app.memory import embeddings as emb
from app.memory import lexicon as lx          # MEM-LEX (30-nov)
from app.memory import multi_query as mq      # MEM-MQ (30-nov)
from app.memory import parquet_cold
from app.memory import ranking as rk
from app.memory.cache_patch import patch as _patch_cache      # R8: caché incremental

logger = logging.getLogger("andromeda.memory")

try:
    from app.observability import diagnostics as diag
except Exception:                                        # pragma: no cover
    class _Nulo:                                         # el registro nunca es obligatorio
        @staticmethod
        def log(*a, **k): pass
        @staticmethod
        def is_enabled(): return False
    diag = _Nulo()

MEMORY_DB_PATH = "data/memory.db"
EMBED_MODEL = os.environ.get("ANDROMEDA_EMBED_MODEL") or "nomic-embed-text"      # modelo por defecto (respaldo)
EMBED_DIM = 768
# Cosenos generales (por modelo: emb.cutoffs); entre ambos, sólo con palabra común.
SIMILARITY_THRESHOLD = 0.55
SEMANTIC_ONLY_MIN = 0.72
_AVISADOS_SIN_EMBED: set[str] = set()
# Compatibilidad 1.1.x. El esquema real: «modelo|dimensión|prefijos».
EMBED_SCHEME = emb.LEGACY_SCHEME_PREFIX
BACKUP_MIN_INTERVAL_S = 600
# AND-16: índice vectorial PARALELO. Al cambiar de modelo, los vectores nuevos se construyen aquí y solo se promueven a
# `memories` en una única transacción cuando cubren todos los hechos; mientras tanto el índice anterior queda intacto.
SHADOW_DDL = ("CREATE TABLE IF NOT EXISTS memory_vec_shadow (mem_id TEXT PRIMARY KEY, vec BLOB NOT NULL, scheme TEXT NOT NULL, "
              "built_at TEXT)")
_STALE_WHERE = ("(valid_until IS NULL OR valid_until='') AND (vec IS NULL OR vec_scheme IS NULL OR vec_scheme NOT LIKE ?) "
                "AND NOT EXISTS (SELECT 1 FROM memory_vec_shadow s WHERE s.mem_id=memories.id AND s.scheme LIKE ?)")
LOG_KEEP = 500
LOG_TTL_DAYS = 30        # decisión de producto (DECISIONES-maestro-ver4.2): el registro que conserva texto para deshacer caduca a los 30 días

from app.memory.store_schema import (  # noqa: F401 — DBG-052: esquema, migraciones 1-4 y evidencias; re-exportados
    _BASE_SCHEMA, EXTERNAL_ORIGINS, INDEPENDENT_KINDS, INFERRED_ORIGINS, _evidence_root, _m1_vectores_blob, _m2_hechos_y_log,
    _m3_bloques, _m4_creencia_y_linaje, belief_of, evidence_kind_of, rollback_m4)


def _migrations():
    from app.data.migration_runner import Migration
    return [Migration(1, "vectores BLOB float32", _m1_vectores_blob),
            Migration(2, "hechos con vigencia y registro", _m2_hechos_y_log),
            Migration(3, "bloques tipados con ámbito (P15)", _m3_bloques),
            Migration(4, "estado declarado/inferido, fechas del hecho y linaje de evidencias (NEW-06/19/23/24)", _m4_creencia_y_linaje)]


def _scope_visible(row_scope: str | None, scope: str | None) -> bool:
    """¿Un recuerdo de ámbito `row_scope` es visible desde `scope`? (mismas reglas que `blocks.list_blocks`, pero None = solo global)."""
    rs = row_scope or "global"
    if scope is None:
        return rs == "global"
    if scope.startswith("only:"):
        return rs == scope[5:]
    return rs in (scope, "global")


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


class _Row:
    __slots__ = ("id", "content", "category", "source", "importance", "created_at", "ts", "valid_until", "vec",
                 "scheme", "origin", "terms", "scope", "belief", "expires_at", "event_date")

    def __init__(self, r):
        self.id, self.content, self.category, self.source = r["id"], r["content"], r["category"], r["source"]
        self.importance, self.created_at = r["importance"], r["created_at"]
        self.ts = rk.parse_ts(r["created_at"])
        self.valid_until = r["valid_until"]
        self.vec = emb.unpack(r["vec"])
        self.scheme = r["vec_scheme"]
        self.origin = r["origin"] or "user"
        self.scope = r["scope"] or "global"
        self.terms = set(rk.content_terms(r["content"]))
        keys = r.keys()
        self.belief = belief_of(self.origin, r["belief"] if "belief" in keys else None)
        self.expires_at = r["expires_at"] if "expires_at" in keys else None
        self.event_date = r["event_date"] if "event_date" in keys else None


class SemanticMemoryStore:
    """Almacén de hechos con búsqueda híbrida. API asíncrona hacia fuera; la base se toca en hilos."""

    def __init__(self, db_path: str = MEMORY_DB_PATH, ollama_url: str | None = None,
                 embed_model: str | None = None):
        from app.ollama_resolver import ollama_url as _unica
        ollama_url = ollama_url or _unica()
        self.db_path = db_path
        self.ollama_url = ollama_url
        self.embed = emb.EmbedClient(ollama_url, embed_model or EMBED_MODEL)
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        self._gen = 0                       # sube con cada escritura propia (invalida la caché)
        self._cache: dict | None = None
        self._last_backup = 0.0
        self.degraded = False
        self.migration_error = ""
        self._search_count = 0
        self._search_hits = 0
        self._suggested: str | None = None
        self._digest_changed = False
        self._recover_if_corrupt()
        self._init_db()
        self._apply_tombstones()
        if not self.degraded:
            try:
                self.expire_log()                 # el registro con texto para deshacer no sobrevive a su caducidad aunque no se escriba nada
            except sqlite3.Error:
                pass
        self._cold_prune(deleted=False)
        self.maybe_backup(force=True)
        logger.info(f"MemoryStore iniciado: {db_path} (modelo {self.embed.model})")

    # ── apertura, integridad y copia ────────────────────────────────────────
    def _backup_path(self) -> Path:
        return Path(self.db_path).with_suffix(".db.bak")

    def _db(self) -> sqlite3.Connection:
        with self._lock:
            if self._conn is None:
                self._conn = open_db(self.db_path, check_same_thread=False)
                self._conn.row_factory = sqlite3.Row
                try:                                   # AND-16: tabla aditiva (CREATE IF NOT EXISTS); una base antigua se lee igual
                    self._conn.execute(SHADOW_DDL)
                    self._conn.commit()
                except sqlite3.Error as exc:           # base de solo lectura: sin índice paralelo, el resto sigue funcionando
                    logger.debug("tabla del índice paralelo no creada: %s", exc)
            return self._conn

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                finally:
                    self._conn = None

    def _is_corrupt(self) -> bool:
        p = Path(self.db_path)
        if not p.exists() or p.stat().st_size == 0:
            return False
        try:
            c = open_db(self.db_path)
            try:
                fila = c.execute("PRAGMA quick_check").fetchone()
            finally:
                c.close()
            return not (fila and fila[0] == "ok")
        except sqlite3.DatabaseError:
            return True

    def _recover_if_corrupt(self) -> None:
        if not self._is_corrupt():
            return
        logger.error("DB de memoria CORRUPTA — intentando recuperar…")
        bak = self._backup_path()
        if bak.exists() and bak.stat().st_size > 0:
            try:
                shutil.copy2(bak, self.db_path)
                if not self._is_corrupt():
                    logger.info("Memoria restaurada desde la copia.")
                    return
            except Exception as exc:                      # noqa: BLE001
                logger.warning(f"Restaurar desde la copia falló: {exc}")
        try:
            destino = Path(self.db_path).with_suffix(f".corrupt-{int(time.time())}.db")
            Path(self.db_path).rename(destino)
            logger.warning(f"DB corrupta archivada en {destino}; se creará una nueva.")
        except Exception as exc:                          # noqa: BLE001
            logger.warning(f"No se pudo archivar la DB corrupta: {exc}")

    def _cold_prune(self, *, deleted: bool = True) -> None:
        try:
            parquet_cold.prune(self, deleted=deleted)
        except Exception as exc:                          # noqa: BLE001 — la capa fría nunca impide abrir ni borrar
            logger.warning("no se pudo limpiar memory_cold: %s", type(exc).__name__)

    def compact_cold(self, *, days: int = LOG_TTL_DAYS, dry_run: bool = False) -> dict:
        """HF121-20: archiva en Parquet los vectores sustituidos. 30 días por defecto: hasta entonces se pueden deshacer."""
        return parquet_cold.compact(self, days=days, dry_run=dry_run)

    def maybe_backup(self, force: bool = False) -> bool:
        """Copia consistente con `Connection.backup()`, como mucho una cada BACKUP_MIN_INTERVAL_S."""
        ahora = time.monotonic()
        if not force and ahora - self._last_backup < BACKUP_MIN_INTERVAL_S:
            return False
        if self._last_backup:                                         # forzada tras borrar u olvidar: tampoco queda en la capa fría
            self._cold_prune()
        src = Path(self.db_path)
        if not src.exists() or src.stat().st_size == 0:
            return False
        try:
            tmp = self._backup_path().with_suffix(".bak.tmp")
            with self._lock:
                dst = sqlite3.connect(str(tmp))  # open_db-ok
                try:
                    self._db().backup(dst)
                finally:
                    dst.close()
            os.replace(tmp, self._backup_path())
            self._last_backup = ahora
            return True
        except Exception as exc:                          # noqa: BLE001
            logger.debug(f"No se pudo crear la copia de memoria: {exc}")
            return False

    # ── tombstones (V2-MEM-02): lo borrado no resucita al restaurar una copia vieja de la base ─────────
    TOMBSTONE_MAX = 50_000

    def _tomb_path(self) -> Path:
        return Path(self.db_path).with_suffix(".tombstones.json")

    def _tomb_doc(self) -> dict:
        try:
            d = json.loads(self._tomb_path().read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _tomb_load(self) -> list[str]:
        return [str(x) for x in self._tomb_doc().get("ids", [])]

    def _tomb_texts_load(self) -> list[str]:
        return [str(x) for x in self._tomb_doc().get("texts", [])]

    def _tomb_write(self, ids: list[str], texts: list[str] | None = None) -> None:
        from app.platform_support.fsutil import atomic_write_json            # CORE-04: toda escritura JSON pasa por fsutil
        # solo ids (UUID) y huellas sha256 del texto normalizado (RET-02: una copia vieja restaurada por el flujo de importación
        # crea ids nuevos, así que el id no basta): nunca contenido
        atomic_write_json(self._tomb_path(), {"ids": ids[-self.TOMBSTONE_MAX:],
                                              "texts": (self._tomb_texts_load() if texts is None else texts)[-self.TOMBSTONE_MAX:]})

    @staticmethod
    def _text_key(texto: str) -> str:
        import hashlib
        norm = re.sub(r"[^\w]+", " ", (texto or "").lower()).strip()
        return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:32] if norm else ""

    def _tomb_add(self, ids: list[str], textos: list[str] | None = None) -> None:
        claves = [k for k in (self._text_key(t) for t in (textos or [])) if k]
        if not ids and not claves:
            return
        with self._lock:
            actuales = self._tomb_load()
            vistos = set(actuales)
            tx = self._tomb_texts_load()
            tvistos = set(tx)
            self._tomb_write(actuales + [i for i in ids if i not in vistos], tx + [k for k in dict.fromkeys(claves) if k not in tvistos])

    def _tomb_remove(self, ids: list[str], textos: list[str] | None = None) -> None:
        with self._lock:
            actuales = self._tomb_load()
            quitar = set(ids)
            tx = self._tomb_texts_load()
            quitar_t = {self._text_key(t) for t in (textos or [])}
            if (quitar & set(actuales)) or (quitar_t & set(tx)):
                self._tomb_write([i for i in actuales if i not in quitar], [k for k in tx if k not in quitar_t])

    def is_tombstoned_text(self, texto: str) -> bool:
        """¿Este texto fue borrado por el usuario? Lo usa la restauración para no resucitarlo (RET-02)."""
        k = self._text_key(texto)
        return bool(k) and k in set(self._tomb_texts_load())

    def _apply_tombstones(self) -> int:
        """Borra de la base los ids con tombstone (p. ej. tras restaurar una copia anterior al borrado). Devuelve cuántos."""
        ids = self._tomb_load()
        if not ids or self.degraded:
            return 0
        n = 0
        with self._lock:
            c = self._db()
            for i in range(0, len(ids), 500):
                parte = ids[i:i + 500]
                q = ",".join("?" * len(parte))
                n += c.execute(f"DELETE FROM memories WHERE id IN ({q})", parte).rowcount   # noqa: S608  # nosec B608 — solo placeholders; los valores van como parámetros
            c.commit()
            if n:
                self._touch()
        if n:
            logger.info("memoria: %d recuerdos borrados antes reaparecieron en una copia restaurada y se han vuelto a borrar", n)
        return n

    def _meta_get(self, key: str) -> str | None:
        try:
            with self._lock:
                r = self._db().execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
            return r[0] if r else None
        except sqlite3.Error:
            return None

    def _meta_set(self, key: str, value: str) -> None:
        try:
            with self._lock:
                c = self._db()
                c.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
                c.commit()
        except sqlite3.Error as exc:
            logger.debug("meta no escrita (%s): %s", key, exc)

    def _init_db(self) -> None:
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        c = open_db(self.db_path)
        try:
            c.execute(_BASE_SCHEMA)
            c.execute("CREATE INDEX IF NOT EXISTS idx_source ON memories(source)")
            c.execute("CREATE INDEX IF NOT EXISTS idx_category ON memories(category)")
            c.commit()
        finally:
            c.close()
        from app.data.migration_runner import run_migrations
        res = run_migrations(self.db_path, _migrations(), backup_root=Path(self.db_path).parent / "backups")
        if not res.ok:
            self.degraded = True
            self.migration_error = res.error
            logger.error("memoria en modo degradado: %s", res.error)
        else:
            self._ensure_perf_indexes()

    def _ensure_perf_indexes(self) -> None:
        """PERF-ARCH: índices que no cambian el esquema (`user_version` intacto, `rollback_m4` los ignora): `memories(root_id)`
        lo consultan seed/consolidación/borrado por cada recuerdo (derivados de una raíz) y sin índice es un recorrido completo."""
        try:
            c = open_db(self.db_path)
            try:
                c.execute("CREATE INDEX IF NOT EXISTS idx_memories_root ON memories(root_id)")
                c.commit()
            finally:
                c.close()
        except sqlite3.Error as exc:                       # una base de solo lectura no impide arrancar
            logger.debug("índice de rendimiento no creado: %s", exc)

    # ── caché en memoria ────────────────────────────────────────────────────
    def _load(self) -> dict:
        """Filas activas + índice invertido. Se reconstruye si cambió la base (propia o de otro proceso)."""
        with self._lock:
            c = self._db()
            dv = c.execute("PRAGMA data_version").fetchone()[0]
            ca = self._cache
            if ca is not None and ca["gen"] == self._gen and ca["dv"] == dv:
                return ca
            rows = [_Row(r) for r in c.execute(
                "SELECT id, content, category, source, importance, created_at, valid_until, vec, vec_scheme, origin, scope, belief, expires_at, event_date "
                "FROM memories WHERE (valid_until IS NULL OR valid_until='') AND COALESCE(belief,'')<>'rejected'").fetchall()]
            inv: dict[str, set[int]] = {}
            for i, r in enumerate(rows):
                for t in r.terms:
                    inv.setdefault(t, set()).add(i)
            self._cache = {"gen": self._gen, "dv": dv, "rows": rows, "inv": inv, "bm25": None}
            return self._cache

    def _touch(self) -> None:
        self._gen += 1

    # ── guardar ─────────────────────────────────────────────────────────────
    async def save(self, content: str, source: str = "chat", category: str = "general", importance: float = 0.5) -> str:
        """Guarda un hecho (compatibilidad: ver `add_fact`). Devuelve el id ('' si estaba vacío)."""
        return await self.add_fact(content, source=source, category=category, importance=importance)

    async def add_fact(self, text: str, *, source: str = "chat", category: str = "general", importance: float = 0.5,
                       origin: str = "user", source_ref: str | None = None, created_at: str | None = None,
                       valid_from: str | None = None, valid_until: str | None = None, confidence: float | None = None,
                       decide: bool = True, decider=None, by: str | None = None, event_date: str | None = None,
                       expires_at: str | None = None, evidence_kind: str | None = None, root_id: str | None = None,
                       belief: str | None = None, scope: str | None = None) -> str:
        """Guarda un hecho tras compararlo con sus vecinos. Devuelve su id (o el del duplicado existente).

        `decider(texto, vecinos) -> (op, id)` permite que un modelo pequeño en segundo plano sustituya a la heurística.
        """
        from app.memory.normalize import clean_fact
        text = clean_fact(text, capitalize=False)
        if not text or self.degraded:
            return ""
        if (by in ("restauración", "importación") or origin == "imported") and \
                (self.is_tombstoned_text(text) or self.is_rejected_text(text)):   # RET-02 + NEW-34: lo borrado o rechazado no reaparece
            return ""
        if (origin or "user").lower() != "user":                         # NEW-19/24: lo que el usuario rechazó o desactivó
            dis = self.disabled_categories()                               # no vuelve desde inferencias ni derivados
            if self.is_rejected_text(text) or category in dis:
                return ""
            if (origin or "").lower() in INFERRED_ORIGINS and "sensitive" in dis:
                from app.memory.structure import es_sensible           # categorías sensibles: solo con opt-in explícito
                if es_sensible(text):
                    return ""
        from app.memory.consolidate import canonical, lang_statement
        orden = lang_statement(text)
        if orden:                                         # orden sobre el idioma: la nueva sustituye a las anteriores
            text = canonical(*orden)
            await self.purge(lambda c, n=text: lang_statement(c) is not None and c.strip().rstrip(".") != n)
        vec = await self.embed.embed_one(text, "document")
        if vec is None and self.embed.model not in _AVISADOS_SIN_EMBED:      # una vez por modelo y proceso, no por recuerdo
            _AVISADOS_SIN_EMBED.add(self.embed.model)
            logger.warning("Sin modelo de embeddings (%s); guardando con búsqueda por palabras.", self.embed.model)
        op, otro = "new", None
        if decide:
            vecinos = await asyncio.to_thread(self._neighbors, text, vec, scope or "global")
            if decider is not None:
                try:
                    r = decider(text, vecinos)
                    op, otro = (await r) if asyncio.iscoroutine(r) else r
                except Exception as exc:                  # noqa: BLE001
                    logger.debug(f"decisor externo falló: {exc}")
                    op, otro = rk.decide_op(text, vecinos)
            else:
                op, otro = rk.decide_op(text, vecinos)
            if op == "update" and vec is not None and otro:
                # con vectores comparables, exige además que el vecino sea realmente parecido
                v_old = await asyncio.to_thread(self._vec_of, otro)
                if v_old is not None and len(v_old) == len(vec) and emb.dot(vec, v_old) < 0.55:
                    op, otro = "new", None
        return await asyncio.to_thread(self._write_fact, text, vec, op, otro, source, category, importance, origin,
                                       source_ref, created_at, valid_from, valid_until, confidence, by or origin,
                                       event_date, expires_at, evidence_kind_of(origin, evidence_kind), root_id, belief,
                                       scope or "global")

    def _vec_of(self, mem_id: str):
        for r in self._load()["rows"]:
            if r.id == mem_id:
                return r.vec
        return None

    def _neighbors(self, text: str, vec, scope: str = "global") -> list[dict]:
        """Vecinos del MISMO ámbito: una preferencia de un proyecto no sustituye ni duplica la de otro (NEW-19/24)."""
        ca = self._load()
        terms = set(rk.content_terms(text))
        cand: dict[int, float] = {}
        for t in terms:
            for i in ca["inv"].get(t, ()):
                cand[i] = cand.get(i, 0.0) + 1.0
        if vec is not None:
            esquema = self._scheme(len(vec))
            for i, r in enumerate(ca["rows"]):
                if r.vec is not None and r.scheme == esquema and len(r.vec) == len(vec):
                    c = emb.dot(vec, r.vec)
                    if c >= 0.8:
                        cand[i] = cand.get(i, 0.0) + 2.0 * c
        cand = {i: v for i, v in cand.items() if (ca["rows"][i].scope or "global") == scope}
        top = sorted(cand.items(), key=lambda kv: -kv[1])[:5]
        return [{"id": ca["rows"][i].id, "content": ca["rows"][i].content} for i, _ in top]

    def _scheme(self, dim: int) -> str:
        return emb.scheme_for(self.embed.model, dim)

    def _write_fact(self, text, vec, op, otro, source, category, importance, origin, source_ref, created_at,
                    valid_from, valid_until, confidence, by, event_date=None, expires_at=None, ev_kind="declaration",
                    root_id=None, belief=None, scope="global") -> str:
        with self._lock:
            c = self._db()
            if otro and c.execute("SELECT 1 FROM memories WHERE id=?", (otro,)).fetchone() is None:
                op, otro = "new", None              # NEW-23: el vecino se borró mientras se decidía: no apoyar a un borrado
            if op == "duplicate" and otro:
                # NEW-23: repetir o recuperar NO es apoyo. Solo una fuente INDEPENDIENTE nueva (declaración del usuario o
                # documento con otra referencia) suma evidencia; inferencias, resúmenes y repeticiones solo cuentan uso.
                c.execute("UPDATE memories SET accessed_at=?, access_count=access_count+1 WHERE id=?", (_now_iso(), otro))
                if ev_kind in INDEPENDENT_KINDS:
                    raiz = _evidence_root(ev_kind, source_ref, root_id, otro)
                    nuevo = c.execute("INSERT OR IGNORE INTO memory_evidence (mem_id, root, kind, source_ref, ts) VALUES (?,?,?,?,?)",
                                      (otro, raiz, ev_kind, source_ref, _now_iso())).rowcount
                    if ev_kind == "declaration":       # el usuario lo dice él mismo: deja de ser una hipótesis
                        c.execute("UPDATE memories SET belief='declared' WHERE id=? AND COALESCE(belief,'') NOT IN "
                                  "('confirmed','rejected')", (otro,))
                    if nuevo:
                        self._recompute_confidence(c, otro)
                        self._log(c, "evidence", otro, None, {"kind": ev_kind}, by)
                c.commit()
                _patch_cache(self, [otro])
                return otro
            mem_id = str(uuid.uuid4())
            creado = created_at or _now_iso()
            raiz = root_id or mem_id
            c.execute(
                "INSERT INTO memories (id, content, embedding, source, category, importance, created_at, accessed_at, "
                "access_count, vec, vec_scheme, valid_from, valid_until, source_ref, origin, confidence, event_date, "
                "expires_at, root_id, evidence_kind, belief, scope) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (mem_id, text, "", source, category, float(importance), creado, None, 0,
                 emb.pack(vec) if vec is not None else None,
                 self._scheme(len(vec)) if vec is not None else None,
                 valid_from or creado, valid_until, source_ref, origin, confidence, event_date, expires_at, raiz, ev_kind,
                 belief if belief in ("declared", "inferred", "confirmed") else None, scope or "global"))
            c.execute("INSERT OR IGNORE INTO memory_evidence (mem_id, root, kind, source_ref, ts) VALUES (?,?,?,?,?)",
                      (mem_id, _evidence_root(ev_kind, source_ref, root_id, mem_id), ev_kind, source_ref, creado))
            self._log(c, "add", mem_id, None, {"text": text[:200]}, by)
            if op == "update" and otro:
                c.execute("UPDATE memories SET valid_until=?, superseded_by=? WHERE id=?", (creado, mem_id, otro))
                self._log(c, "supersede", otro, mem_id, {"text": text[:200]}, by)
            c.commit()
            _patch_cache(self, [mem_id, otro] if (op == "update" and otro) else [mem_id])
        self.maybe_backup()
        return mem_id

    # ── NEW-23: apoyo factual separado del uso ──────────────────────────────
    def _recompute_confidence(self, c: sqlite3.Connection, mem_id: str, allow_lower: bool = False) -> None:
        """Confianza = f(fuentes independientes): 1 → 0,5 · 2 → 0,65 · 3 → 0,8 · tope 0,95. Repetir no la sube; revocar
        una fuente (allow_lower) sí la baja."""
        n = self._independent_count(c, mem_id)
        if n == 0:
            return
        r = c.execute("SELECT confidence FROM memories WHERE id=?", (mem_id,)).fetchone()
        base = float(r["confidence"]) if r and r["confidence"] is not None else 0.5
        calc = min(0.95, 0.5 + 0.15 * (n - 1))
        nueva = calc if allow_lower else max(base, calc)
        c.execute("UPDATE memories SET confidence=? WHERE id=?", (round(nueva, 3), mem_id))

    @staticmethod
    def _independent_count(c: sqlite3.Connection, mem_id: str) -> int:
        return c.execute("SELECT COUNT(DISTINCT root) FROM memory_evidence WHERE mem_id=? AND kind IN ('declaration','document')",
                         (mem_id,)).fetchone()[0]

    def support(self, mem_id: str) -> dict:
        """Apoyo de un dato: fuentes independientes, tipos de evidencia, raíz y usos (que NO son apoyo)."""
        with self._lock:
            c = self._db()
            r = c.execute("SELECT root_id, access_count, confidence, evidence_kind FROM memories WHERE id=?", (mem_id,)).fetchone()
            if r is None:
                raise KeyError(mem_id)
            kinds = [x[0] for x in c.execute("SELECT kind FROM memory_evidence WHERE mem_id=? ORDER BY id", (mem_id,))]
            return {"independent_sources": self._independent_count(c, mem_id), "evidence": kinds, "root": r["root_id"] or mem_id,
                    "uses": int(r["access_count"] or 0), "confidence": r["confidence"], "kind": r["evidence_kind"]}

    def _log(self, c: sqlite3.Connection, op: str, mem_id: str | None, other: str | None, detail: dict, by: str) -> None:
        c.execute("INSERT INTO memory_log (ts, op, mem_id, other_id, detail, by) VALUES (?,?,?,?,?,?)",
                  (_now_iso(), op, mem_id, other, json.dumps(detail, ensure_ascii=False), by))
        c.execute("DELETE FROM memory_log WHERE id <= (SELECT MAX(id) FROM memory_log) - ?", (LOG_KEEP,))
        self._expire_log(c)

    def _expire_log(self, c: sqlite3.Connection, now: float | None = None, days: int | None = None) -> int:
        """Borra del registro lo más viejo que LOG_TTL_DAYS (guarda texto para deshacer: no puede ser eterno). Devuelve cuántos."""
        corte = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime((time.time() if now is None else now) - (days or LOG_TTL_DAYS) * 86400))
        return c.execute("DELETE FROM memory_log WHERE ts < ?", (corte,)).rowcount

    def expire_log(self, now: float | None = None, days: int | None = None) -> int:
        with self._lock:
            c = self._db()
            n = self._expire_log(c, now, days)
            c.commit()
        return n

    # ── buscar ──────────────────────────────────────────────────────────────
    async def search(self, query: str, k: int = 3, category: str | None = None,
                     min_similarity: float = SIMILARITY_THRESHOLD, *, now: float | None = None,
                     include_history: bool = False, scope: str | None = None) -> list[dict]:
        """Los K recuerdos más pertinentes: coseno + BM25 fusionados por posición, con abstención.

        Ámbito (V2-MEM-02): sin `scope` solo se ve lo global; `project:<id>` ve lo global y lo de ese proyecto; `only:project:<id>`
        solo lo de ese proyecto. La memoria de un proyecto nunca aparece en otro."""
        from app.memory.recall import RecallList, RecallResult, found_or_empty, query_ref
        qref, alcance = query_ref(query), scope or "global"
        if self.degraded:                       # NEW-22: sigue siendo una lista vacía, pero dice «no pude consultar»
            return RecallList([], RecallResult("unavailable", [], "store_degraded", alcance, qref, False, True))
        qvec = await self.embed.embed_one(query, "query") if (query or "").strip() else None
        res = await mq.rank(self, query or "", qvec, k, category, min_similarity, now, include_history, scope)    # MEM-MQ
        self._search_count += 1
        if res:
            self._search_hits += 1
        if not (query or "").strip():
            return RecallList(res, RecallResult("skipped", res, "empty_query", alcance, qref, False, False))
        incompleto = qvec is None and self._has_vectors()        # sin vector de consulta: solo se buscó por palabras
        return RecallList(res, found_or_empty(res, scope=alcance, qref=qref, complete=not incompleto,
                                              reason="semantic_unavailable" if incompleto else "", retryable=incompleto))

    recall = search

    async def search_status(self, query: str, k: int = 3, category: str | None = None,
                            min_similarity: float = SIMILARITY_THRESHOLD, *, now: float | None = None,
                            include_history: bool = False, scope: str | None = None, embed_timeout: float = 8.0):
        """Como `search`, pero dice si la consulta se hizo y si fue completa (NEW-22). No cambia lo que `search` devuelve."""
        from app.memory.recall import RecallResult, found_or_empty, query_ref
        qref, alcance = query_ref(query), scope or "global"
        if not (query or "").strip():
            return RecallResult("skipped", [], "empty_query", alcance, qref, False, False)
        if self.degraded:
            return RecallResult("unavailable", [], "store_degraded", alcance, qref, False, True)
        completo, motivo = True, ""
        try:
            qvec = await asyncio.wait_for(self.embed.embed_one(query, "query"), timeout=embed_timeout)
            if qvec is None and self._has_vectors():
                completo, motivo = False, "semantic_unavailable"
        except asyncio.TimeoutError:
            qvec, completo, motivo = None, False, "semantic_timeout"
        except Exception:                                   # noqa: BLE001 — sin vector: se sigue por palabras, marcado parcial
            qvec, completo, motivo = None, False, "semantic_unavailable"
        try:
            res = await mq.rank(self, query, qvec, k, category, min_similarity, now, include_history, scope)      # MEM-MQ
        except Exception as exc:                            # noqa: BLE001
            logger.warning("memoria: consulta fallida (%s)", type(exc).__name__)
            return RecallResult("unavailable", [], "query_failed", alcance, qref, False, True)
        self._search_count += 1
        if res:
            self._search_hits += 1
        return found_or_empty(res, scope=alcance, qref=qref, complete=completo, reason=motivo, retryable=not completo)

    def _has_vectors(self) -> bool:
        return any(r.vec is not None for r in self._load()["rows"])

    # ── NEW-19/24: rechazar, confirmar y categorías desactivadas ────────────
    def _key_list(self, key: str) -> list[str]:
        try:
            v = json.loads(self._meta_get(key) or "[]")
            return [str(x) for x in v] if isinstance(v, list) else []
        except ValueError:
            return []

    OPT_IN_CATEGORIES = frozenset({"sensitive"})            # NEW-19: desactivadas hasta que el usuario las active

    def disabled_categories(self) -> set[str]:
        dis = set(self._key_list("personalization_disabled"))
        optin = set(self._key_list("personalization_optin"))
        return dis | {c for c in self.OPT_IN_CATEGORIES if c not in optin}

    def is_rejected_text(self, texto: str) -> bool:
        return self._text_key(texto) in set(self._key_list("rejected_keys"))

    def set_category_enabled(self, category: str, enabled: bool, *, by: str = "user") -> dict:
        """Desactivar una categoría retira (reversible) lo INFERIDO de ella e impide que se vuelva a deducir.
        Lo que el usuario declaró no se toca: es suyo."""
        cat = (category or "").strip().lower()[:40]
        if not cat:
            raise ValueError("categoría vacía")
        dis = set(self._key_list("personalization_disabled"))
        optin = set(self._key_list("personalization_optin"))
        retirados = 0
        if cat in self.OPT_IN_CATEGORIES:
            (optin.add if enabled else optin.discard)(cat)
            self._meta_set("personalization_optin", json.dumps(sorted(optin)))
        if enabled:
            dis.discard(cat)
        else:
            dis.add(cat)
            with self._lock:
                c = self._db()
                ids = [r[0] for r in c.execute(
                    "SELECT id FROM memories WHERE category=? AND (valid_until IS NULL OR valid_until='') "
                    "AND COALESCE(belief, CASE WHEN COALESCE(origin,'user')='user' THEN 'declared' ELSE 'inferred' END)='inferred'",
                    (cat,)).fetchall()]
                for mid in ids:
                    c.execute("UPDATE memories SET valid_until=? WHERE id=?", (_now_iso(), mid))
                    self._log(c, "expire", mid, None, {"motivo": f"categoría desactivada: {cat}"}, by)
                c.commit()
                self._touch()
                retirados = len(ids)
        self._meta_set("personalization_disabled", json.dumps(sorted(dis)))
        return {"category": cat, "enabled": enabled, "retired": retirados}

    def reject(self, mem_id: str, *, by: str = "user") -> bool:
        """El usuario rechaza un dato: sale del recuerdo y del índice, y no se vuelve a crear desde inferencias o derivados.
        Reversible desde el registro (deshacer)."""
        with self._lock:
            c = self._db()
            r = c.execute("SELECT content, belief FROM memories WHERE id=?", (mem_id,)).fetchone()
            if r is None:
                return False
            c.execute("UPDATE memories SET belief='rejected', valid_until=COALESCE(NULLIF(valid_until,''), ?) WHERE id=?",
                      (_now_iso(), mem_id))
            self._log(c, "reject", mem_id, None, {"antes": r["belief"] or ""}, by)
            c.commit()
            self._touch()
            texto = r["content"]
        keys = self._key_list("rejected_keys")
        k = self._text_key(texto)
        if k not in keys:
            self._meta_set("rejected_keys", json.dumps((keys + [k])[-2000:]))
        return True

    def revoke_source(self, source_ref: str, *, by: str = "user") -> dict:
        """NEW-23: una fuente revocada deja de apoyar. Los datos que SOLO se apoyaban en ella se retiran (reversible);
        los demás recalculan su confianza sin ella."""
        if not source_ref:
            raise ValueError("falta la referencia de la fuente")
        retirados, ajustados = 0, 0
        with self._lock:
            c = self._db()
            afectados = [r[0] for r in c.execute("SELECT DISTINCT mem_id FROM memory_evidence WHERE source_ref=?", (source_ref,))]
            afectados += [r[0] for r in c.execute("SELECT id FROM memories WHERE source_ref=?", (source_ref,))]
            c.execute("DELETE FROM memory_evidence WHERE source_ref=?", (source_ref,))
            for mid in dict.fromkeys(afectados):
                quedan = c.execute("SELECT COUNT(*) FROM memory_evidence WHERE mem_id=?", (mid,)).fetchone()[0]
                fila = c.execute("SELECT source_ref, valid_until, evidence_kind FROM memories WHERE id=?", (mid,)).fetchone()
                if fila is None:
                    continue
                if quedan == 0:
                    # NEW-06/23: marcado como revocado (también sus versiones antiguas): ni la búsqueda con historial ni
                    # una consulta por fecha histórica lo devuelven. Reversible desde el registro.
                    c.execute("UPDATE memories SET valid_until=COALESCE(NULLIF(valid_until,''), ?), evidence_kind='revoked' "
                              "WHERE id=?", (_now_iso(), mid))
                    self._log(c, "revoke", mid, None, {"motivo": "fuente revocada", "valid_until": fila["valid_until"],
                                                       "evidence_kind": fila["evidence_kind"]}, by)
                    retirados += 1
                else:
                    self._recompute_confidence(c, mid, allow_lower=True)
                    ajustados += 1
            c.commit()
            self._touch()
        return {"retired": retirados, "adjusted": ajustados}

    # ── NEW-06: consulta temporal con evidencia y versiones ─────────────────
    def timeline(self, query: str = "", *, as_of: str | None = None, since: str | None = None, until: str | None = None,
                 scope: str | None = None, k: int = 20, basis: str = "recorded"):
        """Qué se sabía en una fecha (`as_of`) o qué cambió en un intervalo (`since`/`until`), con versiones y evidencia.

        Distingue fecha del hecho (`event_date`, None = desconocida), de registro (`created_at`) y vigencia
        (`valid_from`/`valid_until`). Respeta ámbito, rechazos y borrados: lo borrado no existe y lo rechazado no vuelve
        aunque se pida una fecha histórica. Fechas en ISO-8601 UTC (con o sin hora); una fecha sin zona se toma como UTC."""
        from app.memory.recall import RecallResult, found_or_empty, query_ref
        alcance = scope or "global"
        if self.degraded:
            return RecallResult("unavailable", [], "store_degraded", alcance, query_ref(query), False, True)

        def _iso(x, fin=False):
            """A UTC «AAAA-MM-DDTHH:MM:SSZ». Una fecha sola abarca el día entero; un desfase (+02:00) se convierte."""
            if not x:
                return None
            from datetime import datetime, timezone
            x = str(x).strip().replace(" ", "T")
            if len(x) == 10:
                return x + ("T23:59:59Z" if fin else "T00:00:00Z")
            try:
                dt = datetime.fromisoformat(x.replace("Z", "+00:00"))
            except ValueError:
                raise ValueError("fecha no válida") from None
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        a, d, h = _iso(as_of, fin=True), _iso(since), _iso(until, fin=True)
        terms = set(rk.content_terms(query)) if query else set()
        if basis not in ("recorded", "event"):
            raise ValueError("basis: recorded | event")
        with self._lock:
            c = self._db()
            rows = c.execute("SELECT * FROM memories WHERE COALESCE(belief,'')<>'rejected' "
                             "AND COALESCE(evidence_kind,'')<>'revoked' ORDER BY created_at").fetchall()
            evid: dict[str, list[str]] = {}
            for mid, kind in c.execute("SELECT mem_id, kind FROM memory_evidence ORDER BY id"):
                evid.setdefault(mid, []).append(kind)
        out, sin_fecha = [], 0
        for r in rows:
            if not _scope_visible(r["scope"], scope):
                continue
            if terms and not (terms & set(rk.content_terms(r["content"]))):
                continue
            desde = r["valid_from"] or r["created_at"]
            hasta = r["valid_until"] or None
            if a and not (desde <= a and (hasta is None or hasta > a)):
                continue
            if basis == "event" and (d or h):
                # Por fecha DEL HECHO: un dato sin fecha conocida no se coloca en el intervalo (ni dentro ni fuera); se
                # cuenta y la respuesta queda «parcial», porque podría pertenecer a él.
                try:
                    ev = _iso(r["event_date"]) if r["event_date"] else None
                except ValueError:                          # fecha guardada ilegible: se trata como desconocida
                    ev = None
                if ev is None:
                    sin_fecha += 1
                    continue
                if not ((d is None or ev >= d) and (h is None or ev <= h)):
                    continue
            elif d or h:
                cambios = [t for t in (r["created_at"], hasta) if t]
                if not any((d is None or t >= d) and (h is None or t <= h) for t in cambios):
                    continue
            out.append({"evidence": evid.get(r["id"], []), "id": r["id"], "content": r["content"], "recorded_at": r["created_at"],
                        "event_date": r["event_date"], "event_date_known": bool(r["event_date"]),
                        "valid_from": desde, "valid_until": hasta, "superseded_by": r["superseded_by"],
                        "origin": r["origin"] or "user", "belief": belief_of(r["origin"], r["belief"]),
                        "source_ref": r["source_ref"], "root": r["root_id"] or r["id"], "scope": r["scope"] or "global"})
        out = out[-k:] if k else out
        if sin_fecha:
            return found_or_empty(out, scope=alcance, qref=query_ref(query), complete=False,
                                  reason="event_date_unknown", retryable=False)
        return found_or_empty(out, scope=alcance, qref=query_ref(query), complete=True)

    def _rank(self, query: str, qvec, k: int, category, min_similarity: float, now, include_history: bool,
              scope: str | None = None, touch: bool = True) -> list[dict]:
        ca = self._load()
        rows: list[_Row] = ca["rows"]
        if include_history:
            rows = rows + self._superseded_rows()
        if not rows:
            return []
        now = time.time() if now is None else now
        tr = rk.time_range(query, now)
        q_tags = lx.tags_consulta(rk.strip_phrase(query, tr))   # MEM-LEX: conceptos es/ca/en («ordinador» ≈ «portàtil»), palabra entera
        q_terms = rk.content_terms(rk.strip_phrase(query, tr)) + sorted(q_tags)
        qset = set(q_terms)
        q_need = (qset - rk.WEAK_TERMS) or qset          # AUD-MEM-10: compartir solo «llama»/«favorito» no basta
        ahora_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
        idx = [i for i, r in enumerate(rows) if (not category or r.category == category) and _scope_visible(r.scope, scope)
               and not (r.expires_at and r.expires_at <= ahora_iso) and r.belief != "rejected"]
        if not idx:
            return []

        # lista léxica (BM25 sobre las filas candidatas)
        lex: dict[int, float] = {}
        if q_terms:
            clave = "bm25t" if q_tags else "bm25"             # MEM-LEX: con conceptos en la consulta, BM25 sobre textos etiquetados
            textos = [lx.tagged(rows[i].content) if q_tags else rows[i].content for i in idx]
            bm = ca.get(clave) if (ca.get(clave) is not None and len(idx) == len(rows) and not include_history) else rk.BM25(textos)
            if len(idx) == len(rows) and not include_history:
                ca[clave] = bm
            for i, s in zip(idx, bm.score(q_terms), strict=True):
                if s > 0 and ((rows[i].terms | lx.tags_of(rows[i].content)) if q_tags else rows[i].terms) & q_need:
                    lex[i] = s

        # lista densa (sólo vectores del MISMO esquema que la consulta)
        dense: dict[int, float] = {}
        if qvec is not None:
            esquema = self._scheme(len(qvec))
            lo, hi = emb.cutoffs(self.embed.model, min_similarity, SEMANTIC_ONLY_MIN)
            for i in idx:
                r = rows[i]
                if r.vec is not None and r.scheme == esquema and len(r.vec) == len(qvec):
                    cos = emb.dot(qvec, r.vec)
                    if cos >= lo and (i in lex or cos >= hi):
                        dense[i] = cos

        # admitidos por el tiempo de la consulta, aunque no compartan palabras
        enrango = {i for i in idx if tr is not None and tr.contains(rows[i].ts)}
        admitidos = set(lex) | set(dense) | enrango
        if not admitidos:
            return []
        fused = rk.rrf([sorted(dense, key=lambda i: -dense[i]), sorted(lex, key=lambda i: -lex[i])])
        out = []
        for i in admitidos:
            r = rows[i]
            edad = max((now - r.ts) / 86400.0, 0.0) if r.ts is not None else 0.0
            sc = fused.get(i, 0.0) * rk.recency_factor(edad) * rk.importance_factor(r.importance)
            if i in enrango:
                sc += 0.05 + 1e-4 * (r.ts or 0) / 1e9                 # el tiempo pedido manda; entre iguales, lo más reciente
            sim = dense.get(i)
            if sim is None:
                s = lex.get(i, 0.0)
                sim = s / (s + 3.0)
            out.append((sc, i, sim))
        out.sort(key=lambda t: -t[0])
        top = out[:k]
        if top and not include_history and touch:
            ahora = _now_iso()
            with self._lock:
                c = self._db()
                c.executemany("UPDATE memories SET access_count=access_count+1, accessed_at=? WHERE id=?",
                              [(ahora, rows[i].id) for _, i, _ in top])
                c.commit()
        return [{"id": rows[i].id, "content": rows[i].content, "similarity": round(sim, 3), "score": round(sc, 5),
                 "category": rows[i].category, "source": rows[i].source, "importance": rows[i].importance,
                 "created_at": rows[i].created_at, "origin": rows[i].origin, "belief": rows[i].belief,
                 "event_date": rows[i].event_date, "scope": rows[i].scope, "valid_until": rows[i].valid_until or None}
                for sc, i, sim in top]

    def _superseded_rows(self) -> list[_Row]:
        with self._lock:
            c = self._db()
            rows = [_Row(r) for r in c.execute(
                "SELECT id, content, category, source, importance, created_at, valid_until, vec, vec_scheme, origin, scope, belief, expires_at, event_date "
                "FROM memories WHERE valid_until IS NOT NULL AND valid_until<>'' AND COALESCE(belief,'')<>'rejected' "
                "AND COALESCE(evidence_kind,'')<>'revoked'").fetchall()]
        return parquet_cold.fill(rows, self.db_path)                  # HF121-20: vectores archivados, solo de los meses que hagan falta

    # ── lectura y gestión ───────────────────────────────────────────────────
    def get_stats(self) -> dict:
        with self._lock:
            c = self._db()
            vigentes = "FROM memories WHERE (valid_until IS NULL OR valid_until='')"      # los sustituidos se cuentan aparte: el desglose suma el total
            stats = {"total": c.execute(f"SELECT COUNT(*) {vigentes}").fetchone()[0]}   # noqa: S608  # nosec B608 — constante interna
            stats["superseded"] = c.execute("SELECT COUNT(*) FROM memories WHERE valid_until IS NOT NULL AND valid_until<>''").fetchone()[0]
            stats["by_category"] = dict(c.execute(f"SELECT category, COUNT(*) {vigentes} GROUP BY category").fetchall())   # noqa: S608  # nosec B608
            stats["by_source"] = dict(c.execute(f"SELECT source, COUNT(*) {vigentes} GROUP BY source").fetchall())   # noqa: S608  # nosec B608
            stats["by_origin"] = dict(c.execute(f"SELECT COALESCE(origin,'user'), COUNT(*) {vigentes} GROUP BY 1").fetchall())   # noqa: S608  # nosec B608
            avg = c.execute(f"SELECT AVG(LENGTH(content)) {vigentes}").fetchone()[0]   # noqa: S608  # nosec B608
            stats["avg_content_chars"] = round(avg, 1) if avg else 0
            stats["stale_vectors"] = self.stale_count()
        try:
            stats["db_size_kb"] = round(Path(self.db_path).stat().st_size / 1024, 1)
        except OSError:
            stats["db_size_kb"] = 0
        stats["embed_model"] = self.embed.model
        stats["search_count"] = self._search_count
        stats["search_hit_rate"] = round(self._search_hits / self._search_count, 3) if self._search_count else 0.0
        return stats

    async def list_all(self, limit: int = 200, include_superseded: bool = False) -> list[dict]:
        def _q():
            with self._lock:
                filtro = "" if include_superseded else "WHERE valid_until IS NULL OR valid_until=''"
                return self._db().execute(
                    f"SELECT id, content, category, source, importance, created_at, valid_until, origin, confidence FROM memories "   # noqa: S608  # nosec B608 — solo interpola constantes internas; los valores van como parámetros
                    f"{filtro} ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        rows = await asyncio.to_thread(_q)
        return [{"id": r["id"], "content": r["content"], "category": r["category"], "source": r["source"],
                 "importance": r["importance"], "created_at": r["created_at"], "origin": r["origin"] or "user",
                 "valid_until": r["valid_until"], "confidence": r["confidence"]} for r in rows]

    async def delete(self, memory_id: str, *, by: str = "user", _backup: bool = True) -> bool:
        """Borra un hecho. Deja tombstone (no resucita al restaurar una copia vieja) y refresca la copia interna para que
        deje de contener el contenido. El `memory_log` conserva el texto para poder deshacer (límite LOG_KEEP)."""
        def _d():
            with self._lock:
                c = self._db()
                fila = c.execute("SELECT id, content, source, category, importance, created_at, origin FROM memories WHERE id=?",
                                 (memory_id,)).fetchone()
                if fila is None:
                    return True
                # NEW-23/24: borrar un dato borra también sus DERIVADOS (resúmenes/consolidaciones con la misma raíz):
                # si no, el resumen mantendría viva la idea borrada. Cada uno deja tombstone y registro (se puede deshacer).
                derivados = c.execute(
                    "SELECT id, content, source, category, importance, created_at, origin FROM memories "
                    "WHERE root_id=? AND id<>? AND evidence_kind='derived'", (memory_id, memory_id)).fetchall()
                for f in [fila, *derivados]:
                    self._tomb_add([f["id"]], [f["content"]])
                    self._log(c, "delete", f["id"], None, dict(f), by)
                    c.execute("DELETE FROM memories WHERE id=?", (f["id"],))
                    c.execute("DELETE FROM memory_evidence WHERE mem_id=?", (f["id"],))
                    self._shadow_drop(c, f["id"])
                c.commit()
                self._touch()
            if _backup:
                self.maybe_backup(force=True)
            return True
        return await asyncio.to_thread(_d)

    async def forget_matching(self, objetivo: str, textos: list[str] | tuple[str, ...] = (), *, by: str = "user") -> dict:
        """«olvida que…» en el almacén (AUD-MEM-03 + olvido con sustitución). Mira TODO, también lo sustituido. Un recuerdo que
        menciona lo olvidado (ranking.mentions) o coincide con una frase ya olvidada del perfil (`textos`) se reescribe con su
        parte vigente si trae una sustitución separable (ranking.vigente_tras_olvido); si no, se borra como antes."""
        from app.memory.ranking import forget_terms, mentions, vigente_tras_olvido
        claves = forget_terms(objetivo)
        norm = lambda t: re.sub(r"[^\w]+", " ", (t or "").lower()).strip()      # noqa: E731
        objetivos = {norm(t) for t in textos if t}
        res = {"borrados": 0, "reescritos": 0}
        for rec in await self.list_all(limit=1_000_000, include_superseded=True):
            c = rec.get("content") or ""
            if not (mentions(claves, c) or norm(c) in objetivos):
                continue
            vigente = vigente_tras_olvido(claves, c)
            if vigente and await self.rewrite_forgotten(rec["id"], vigente, by=by):
                res["reescritos"] += 1
            elif await self.delete(rec["id"], by=by):
                res["borrados"] += 1
        return res

    async def rewrite_forgotten(self, memory_id: str, nuevo: str, *, by: str = "user") -> bool:
        """Olvido con sustitución (DECISIONES 30-nov): el recuerdo pasa a decir solo lo vigente («Vivo en Bolonia»). El vector
        del texto viejo se quita (pendiente de reindexar, como AUD-MEM-05), los DERIVADOS se borran (resumían lo olvidado) y la
        huella del texto viejo queda en tombstone para que una copia restaurada no lo resucite. Se puede deshacer (op «rewrite»)."""
        def _r():
            with self._lock:
                c = self._db()
                fila = c.execute("SELECT id, content FROM memories WHERE id=?", (memory_id,)).fetchone()
                if fila is None or not (nuevo or "").strip():
                    return False
                derivados = c.execute(
                    "SELECT id, content, source, category, importance, created_at, origin FROM memories "
                    "WHERE root_id=? AND id<>? AND evidence_kind='derived'", (memory_id, memory_id)).fetchall()
                for f in derivados:
                    self._tomb_add([f["id"]], [f["content"]])
                    self._log(c, "delete", f["id"], None, dict(f), by)
                    c.execute("DELETE FROM memories WHERE id=?", (f["id"],))
                    c.execute("DELETE FROM memory_evidence WHERE mem_id=?", (f["id"],))
                c.execute("UPDATE memories SET content=?, vec=NULL, vec_scheme=NULL WHERE id=?", (nuevo, memory_id))
                self._shadow_drop(c, memory_id)
                self._tomb_add([], [fila["content"]])
                self._log(c, "rewrite", memory_id, None, {"antes": fila["content"], "despues": nuevo}, by)
                c.commit()
                self._touch()
            self.maybe_backup(force=True)          # la copia interna deja de contener el texto olvidado
            return True
        return await asyncio.to_thread(_r)

    async def clear(self) -> int:
        def _c():
            with self._lock:
                c = self._db()
                filas = c.execute("SELECT id, content FROM memories").fetchall()
                ids = [r[0] for r in filas]
                self._tomb_add(ids, [r[1] for r in filas])
                c.execute("DELETE FROM memories")
                c.execute("DELETE FROM memory_vec_shadow")
                c.execute("DELETE FROM memory_log")
                c.commit()
                self._touch()
            self.maybe_backup(force=True)
            return len(ids)
        return await asyncio.to_thread(_c)

    def purge_scope_sync(self, scope: str) -> int:
        """AND-58: borra TODO lo de un ámbito `project:<id>` (hechos vigentes y sustituidos, evidencias, vectores paralelos y su
        rastro en `memory_log`: purgar no se puede deshacer). Solo ámbitos de proyecto bien formados; `global` y cualquier otra
        cosa se rechazan. Dejan tombstone (solo id y huella) para que una copia vieja no los resucite."""
        import re as _re
        if not isinstance(scope, str) or not _re.fullmatch(r"project:[A-Za-z0-9-]{6,64}", scope):
            raise ValueError("ámbito de proyecto no válido")
        with self._lock:
            c = self._db()
            filas = c.execute("SELECT id, content FROM memories WHERE scope=?", (scope,)).fetchall()
            ids = [f["id"] for f in filas]
            if not ids:
                return 0
            self._tomb_add(ids, [f["content"] for f in filas])
            for i in range(0, len(ids), 500):
                parte = ids[i:i + 500]
                q = ",".join("?" * len(parte))
                c.execute(f"DELETE FROM memory_evidence WHERE mem_id IN ({q})", parte)             # noqa: S608  # nosec B608 — solo placeholders
                c.execute(f"DELETE FROM memory_vec_shadow WHERE mem_id IN ({q})", parte)           # noqa: S608  # nosec B608
                c.execute(f"DELETE FROM memory_log WHERE mem_id IN ({q}) OR other_id IN ({q})", [*parte, *parte])   # noqa: S608  # nosec B608
                c.execute(f"DELETE FROM memories WHERE id IN ({q})", parte)                        # noqa: S608  # nosec B608
            c.commit()
            self._touch()
        self.maybe_backup(force=True)                            # la copia interna deja de contener el proyecto borrado
        return len(ids)

    async def purge_scope(self, scope: str) -> int:
        return await asyncio.to_thread(self.purge_scope_sync, scope)

    async def purge(self, predicado) -> int:
        """Borra los recuerdos que cumplen `predicado` Y su rastro en `memory_log` (decisión: purgar no se puede deshacer, así que el
        registro no conserva el texto purgado). Los tombstones sí quedan (solo id y huella)."""
        n, ids = 0, []
        for rec in await self.list_all(limit=100000, include_superseded=True):
            if predicado(rec.get("content") or "") and await self.delete(rec["id"], _backup=False):
                n += 1
                ids.append(rec["id"])
        if ids:
            await asyncio.to_thread(self._forget_log, ids)
        if n:
            await asyncio.to_thread(self.maybe_backup, True)           # una sola copia al final, no una por fila
        return n

    def _forget_log(self, ids: list[str]) -> None:
        with self._lock:
            c = self._db()
            for i in range(0, len(ids), 500):
                parte = ids[i:i + 500]
                q = ",".join("?" * len(parte))
                c.execute(f"DELETE FROM memory_log WHERE mem_id IN ({q}) OR other_id IN ({q})", [*parte, *parte])   # noqa: S608  # nosec B608 — solo placeholders
            c.commit()

    async def delete_texts(self, textos: list[str]) -> int:
        norm = lambda t: re.sub(r"[^\w]+", " ", (t or "").lower()).strip()      # noqa: E731
        objetivos = {norm(t) for t in textos if t}
        return await self.purge(lambda c: norm(c) in objetivos) if objetivos else 0

    # ── registro y deshacer ─────────────────────────────────────────────────
    def history(self, limit: int = 50) -> list[dict]:
        with self._lock:
            self._expire_log(self._db())
            self._db().commit()
            rows = self._db().execute("SELECT * FROM memory_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [{"id": r["id"], "ts": r["ts"], "op": r["op"], "mem_id": r["mem_id"], "other_id": r["other_id"],
                 "detail": json.loads(r["detail"] or "{}"), "by": r["by"], "undone": bool(r["undone"])} for r in rows]

    def undo(self, log_id: int) -> bool:
        """Deshace una operación del registro. False si no existe o ya estaba deshecha."""
        with self._lock:
            c = self._db()
            e = c.execute("SELECT * FROM memory_log WHERE id=?", (log_id,)).fetchone()
            if e is None or e["undone"]:
                return False
            op, mem_id, other = e["op"], e["mem_id"], e["other_id"]
            if op == "add":
                c.execute("DELETE FROM memories WHERE id=?", (mem_id,))
                self._tomb_add([mem_id])
            elif op == "supersede":                        # mem_id = el viejo, other = el nuevo
                c.execute("UPDATE memories SET valid_until=NULL, superseded_by=NULL WHERE id=?", (mem_id,))
                c.execute("DELETE FROM memories WHERE id=?", (other,))
            elif op == "delete":
                d = json.loads(e["detail"] or "{}")
                if not d.get("content"):
                    return False
                c.execute("INSERT OR IGNORE INTO memories (id, content, embedding, source, category, importance, created_at, "
                          "origin) VALUES (?,?,?,?,?,?,?,?)",
                          (mem_id, d["content"], "", d.get("source", "chat"), d.get("category", "general"),
                           d.get("importance", 0.5), d.get("created_at") or _now_iso(), d.get("origin", "user")))
                self._tomb_remove([mem_id], [d["content"]])   # deshacer el borrado: el reinicio no debe volver a borrarlo
            elif op == "reject":                            # NEW-24: deshacer un rechazo devuelve el dato y permite recrearlo
                d = json.loads(e["detail"] or "{}")
                fila = c.execute("SELECT content FROM memories WHERE id=?", (mem_id,)).fetchone()
                c.execute("UPDATE memories SET belief=?, valid_until=NULL WHERE id=?", (d.get("antes") or None, mem_id))
                if fila is not None:
                    k = self._text_key(fila["content"])
                    keys = [x for x in self._key_list("rejected_keys") if x != k]
                    c.execute("INSERT INTO meta (key, value) VALUES ('rejected_keys', ?) ON CONFLICT(key) DO UPDATE SET "
                              "value=excluded.value", (json.dumps(keys),))
            elif op == "revoke":                            # deshacer una revocación: vuelve como estaba (sin la evidencia borrada)
                d = json.loads(e["detail"] or "{}")
                c.execute("UPDATE memories SET valid_until=?, evidence_kind=? WHERE id=?",
                          (d.get("valid_until"), d.get("evidence_kind"), mem_id))
            elif op == "rewrite":                           # olvido con sustitución: vuelve el texto completo (sin vector)
                d = json.loads(e["detail"] or "{}")
                if not d.get("antes"):
                    return False
                c.execute("UPDATE memories SET content=?, vec=NULL, vec_scheme=NULL WHERE id=?", (d["antes"], mem_id))
                self._shadow_drop(c, mem_id)
                self._tomb_remove([], [d["antes"]])
            elif op == "expire":                            # caducado o retirado por categoría: vuelve a estar vigente
                c.execute("UPDATE memories SET valid_until=NULL WHERE id=?", (mem_id,))
            else:
                return False
            c.execute("UPDATE memory_log SET undone=1 WHERE id=?", (log_id,))
            c.commit()
            self._touch()
        return True

    # ── vectores: esquema, modelo y re-embebido en segundo plano ────────────
    def current_scheme(self, dim: int | None = None) -> str:
        return self._scheme(dim or EMBED_DIM)

    def _scheme_like(self) -> str:
        """Patrón del esquema del modelo ACTUAL (cualquier dimensión): «modelo|%|prefijos»."""
        sp = emb.spec_for(self.embed.model)
        return f"{emb.full_name(self.embed.model)}|%|{sp.prefix_id}"

    def stale_count(self) -> int:
        """Hechos activos sin vector o calculados con otro modelo/prefijos (no comparables con los de ahora) y que aún no
        tienen su vector nuevo en el índice paralelo."""
        like = self._scheme_like()
        with self._lock:
            return self._db().execute(
                f"SELECT COUNT(*) FROM memories WHERE {_STALE_WHERE}", (like, like)).fetchone()[0]   # noqa: S608  # nosec B608 — constante interna

    @staticmethod
    def _shadow_drop(c, mem_id: str) -> None:
        """El vector paralelo de un hecho cambiado o borrado deja de valer (se recalcula)."""
        try:
            c.execute("DELETE FROM memory_vec_shadow WHERE mem_id=?", (mem_id,))
        except sqlite3.Error:
            pass

    def shadow_count(self) -> int:
        with self._lock:
            try:
                return self._db().execute("SELECT COUNT(*) FROM memory_vec_shadow").fetchone()[0]
            except sqlite3.Error:
                return 0

    def discard_shadow(self, keep_like: str | None = None) -> int:
        """Descarta el índice paralelo (o lo que no sea del esquema `keep_like`). El índice activo no se toca."""
        with self._lock:
            c = self._db()
            if keep_like is None:
                cur = c.execute("DELETE FROM memory_vec_shadow")
            else:
                cur = c.execute("DELETE FROM memory_vec_shadow WHERE scheme NOT LIKE ?", (keep_like,))
            c.commit()
            return cur.rowcount or 0

    def swap_index(self) -> int:
        """Conmuta ATÓMICAMENTE al índice nuevo: en una sola transacción los vectores paralelos pasan a `memories`. Solo si
        ya no queda ningún hecho por reindexar; si algo falla, rollback y el índice anterior sigue intacto. Devuelve filas
        promovidas (0 = nada que conmutar)."""
        like = self._scheme_like()
        with self._lock:
            c = self._db()
            if self.stale_count() > 0:
                return 0                                         # el índice nuevo aún no cubre todo: no se conmuta
            hay = c.execute("SELECT COUNT(*) FROM memory_vec_shadow s JOIN memories m ON m.id=s.mem_id WHERE s.scheme LIKE ?",
                            (like,)).fetchone()[0]
            if not hay:
                c.execute("DELETE FROM memory_vec_shadow")
                c.commit()
                return 0
        self.maybe_backup(force=True)                            # copia de seguridad del índice anterior antes de conmutar
        with self._lock:
            c = self._db()
            try:
                cur = c.execute(
                    "UPDATE memories SET vec=(SELECT vec FROM memory_vec_shadow s WHERE s.mem_id=memories.id), "
                    "vec_scheme=(SELECT scheme FROM memory_vec_shadow s WHERE s.mem_id=memories.id) "
                    "WHERE id IN (SELECT mem_id FROM memory_vec_shadow WHERE scheme LIKE ?)", (like,))
                n = cur.rowcount
                c.execute("DELETE FROM memory_vec_shadow")
                c.commit()
            except sqlite3.Error:
                c.rollback()
                raise
            self._touch()
            return n

    def ensure_embed_scheme(self) -> int:
        """Compatibilidad con 1.1.x. Ya NO borra vectores: sólo cuenta cuántos hay que recalcular."""
        return self.stale_count()

    async def select_model(self) -> str:
        """Modelo de embeddings activo. Forzado (env/ajustes) manda; en automático se MANTIENE el último elegido (persistido en
        `meta`) mientras siga instalado: instalar uno «mejor» no cambia el espacio solo (cambiarlo reindexa todo); queda como
        `suggested`. Registra también el digest informado por Ollama y detecta que el mismo nombre ahora tenga otros pesos."""
        instalados = await self.embed.list_installed()
        if not instalados:
            return self.embed.model
        from app.memory.embedding_catalog import saved_choice
        forzado = os.environ.get("ANDROMEDA_EMBED_MODEL") or saved_choice() or None
        auto = emb.choose_model(instalados)
        if forzado:
            elegido = emb.choose_model(instalados, forced=forzado)
        else:
            previo = self._meta_get("embed_active")
            elegido = next((n for n in instalados if previo and emb.full_name(n) == emb.full_name(previo)), None) or auto
        self._suggested = auto if (auto and elegido and auto != elegido) else None
        if elegido and elegido != self.embed.model:
            logger.info("modelo de embeddings: %s → %s", self.embed.model, elegido)
            self.embed.model = elegido
            self.embed._off_until = 0.0
        if elegido:
            self._meta_set("embed_active", elegido)
            dig, previo_d = self.embed.digest_of(elegido), self._meta_get("embed_digest")
            prev_key = self._meta_get("embed_digest_model")
            if prev_key != emb.full_name(elegido):                # otro modelo: el digest guardado ya no es comparable
                previo_d = None
            self._digest_changed = bool(previo_d and dig and previo_d != dig)
            if dig and not self._digest_changed:
                self._meta_set("embed_digest", dig)
                self._meta_set("embed_digest_model", emb.full_name(elegido))
        return self.embed.model

    def accept_embed_digest(self) -> None:
        """El usuario confirma que los pesos nuevos del mismo modelo son los esperados (apaga el aviso `digest_changed`)."""
        dig = self.embed.digest_of()
        if dig:
            self._meta_set("embed_digest", dig)
            self._meta_set("embed_digest_model", emb.full_name(self.embed.model))
        self._digest_changed = False

    def embeddings_status(self) -> dict:
        """Estado para la biblioteca: modelo, dimensión, cuántos hechos faltan por reindexar y si hay una tarea en marcha."""
        with self._lock:
            total = self._db().execute("SELECT COUNT(*) FROM memories WHERE (valid_until IS NULL OR valid_until='')").fetchone()[0]
        st = dict(getattr(self, "_reindex", None) or {"running": False, "done": 0, "total": 0, "error": None})
        pend = self.stale_count()
        return {"model": self.embed.model, "dim": self.embed.dim, "facts": total, "pending": pend, "indexed": total - pend,
                "running": st["running"], "done": st["done"], "batch_total": st["total"],
                "error": st.get("error") or self.embed.last_error, "last_ok": self.embed.last_ok or None,
                "suggested": self._suggested, "digest_changed": self._digest_changed,
                "identity": emb.identity(self.embed.model, self.embed.dim or 0, digest=self.embed.digest_of()),
                "truncated_inputs": self.embed.truncated_inputs, "shadow": self.shadow_count()}

    async def backfill_embeddings(self, limite: int = 2000, batch: int = 32) -> int:
        """Una sola tarea a la vez (si ya hay una, no lanza otra)."""
        st = getattr(self, "_reindex", None)
        if st and st["running"]:
            return 0
        self._reindex = {"running": True, "done": 0, "total": 0, "error": None}
        try:
            return await self._backfill(limite, batch)
        except Exception as exc:                          # noqa: BLE001
            self._reindex["error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
            raise
        finally:
            self._reindex["running"] = False

    async def _backfill(self, limite: int = 2000, batch: int = 32) -> int:
        """Calcula (por lotes) el vector de los hechos sin él o con otro esquema. Reanudable: lo hecho queda hecho.
        AND-16: si el hecho ya tenía un vector de otro modelo, el nuevo se construye en el índice PARALELO y solo se conmuta
        (atómicamente) cuando cubre todo; un fallo a mitad deja el índice anterior intacto."""
        like = self._scheme_like()

        def _pend():
            with self._lock:
                self.discard_shadow(like)                      # una construcción abandonada de OTRO modelo no se reutiliza
                return self._db().execute(
                    f"SELECT id, content, (vec IS NOT NULL AND vec_scheme IS NOT NULL) AS tenia FROM memories WHERE {_STALE_WHERE} LIMIT ?",   # noqa: S608  # nosec B608 — constante interna
                    (like, like, limite)).fetchall()
        filas = await asyncio.to_thread(_pend)
        self._reindex["total"] = len(filas)
        hechos = 0
        from app.core.resource_budget import BUDGET
        for i in range(0, len(filas), batch):
            lote = filas[i:i + batch]
            motivo = BUDGET.background_blocked("embed")          # POST-OPS-01: el trabajo de fondo cede ante lo interactivo
            if motivo:
                self._reindex["paused"] = motivo
                break                                             # pausado, no perdido: se reanuda en la siguiente llamada
            self._reindex.pop("paused", None)
            vecs = await self.embed.embed_batch([f["content"] for f in lote], "document")
            if not any(v is not None for v in vecs):
                self._reindex["error"] = self.embed.last_error or "el modelo dejó de responder"
                break                                         # el modelo dejó de responder; se reanudará
            def _w(lote=lote, vecs=vecs):
                n = 0
                ahora = _now_iso()
                with self._lock:
                    c = self._db()
                    for f, v in zip(lote, vecs, strict=True):
                        if v is None:
                            continue
                        if f["tenia"]:                        # hay un índice anterior que proteger: vector al paralelo
                            c.execute("INSERT OR REPLACE INTO memory_vec_shadow (mem_id, vec, scheme, built_at) VALUES (?,?,?,?)",
                                      (f["id"], emb.pack(v), self._scheme(len(v)), ahora))
                        else:
                            c.execute("UPDATE memories SET vec=?, vec_scheme=? WHERE id=?", (emb.pack(v), self._scheme(len(v)), f["id"]))
                        n += 1
                    c.commit()
                    self._touch()
                return n
            hechos += await asyncio.to_thread(_w)
            self._reindex["done"] = hechos
            await asyncio.sleep(0)                            # cede el bucle entre lotes
        try:
            promovidas = await asyncio.to_thread(self.swap_index)
            if promovidas:
                self._reindex["swapped"] = promovidas
        except sqlite3.Error as exc:                          # el índice anterior sigue en su sitio; se reintentará
            self._reindex["error"] = f"swap: {type(exc).__name__}: {str(exc)[:120]}"
        return hechos

    # ── exportar ────────────────────────────────────────────────────────────
    async def export(self, fmt: str = "json") -> str:
        """Todos los hechos (también los sustituidos, marcados) en JSON o Markdown, para portabilidad."""
        items = await self.list_all(limit=1_000_000, include_superseded=True)
        if fmt == "json":
            return json.dumps({"exported_at": _now_iso(), "memories": items}, ensure_ascii=False, indent=2)
        lineas = ["# Memoria de Andromeda", f"_Exportada el {_now_iso()}_", ""]
        for it in sorted(items, key=lambda x: x["created_at"] or ""):
            marca = f" _(sustituido el {it['valid_until'][:10]})_" if it.get("valid_until") else ""
            quien = {"user": "", "extractor": " · detectado", "ai": " · escrito por la IA", "import": " · importado",
                     "web": " · a partir de una web", "mcp": " · a partir de una herramienta MCP", "file": " · a partir de un documento"}.get(it["origin"], "")
            lineas.append(f"- {it['content']}{marca} — {(it['created_at'] or '')[:10]}{quien}")
        return "\n".join(lineas) + "\n"

    # ── utilidades heredadas ────────────────────────────────────────────────
    async def _embed(self, text: str, kind: str = "document"):
        """Compatibilidad: un vector (lista) o None."""
        v = await self.embed.embed_one(text, kind)
        return list(v) if v is not None else None

    @staticmethod
    def _cosine_similarity(a, b) -> float:
        if len(a) != len(b):
            return 0.0
        na, nb = emb.normalize(a), emb.normalize(b)
        if na is None or nb is None:
            return 0.0
        return emb.dot(na, nb) if any(na) and any(nb) else 0.0

    @staticmethod
    def _classify_category(text: str) -> str:
        t = text.lower()
        if any(w in t for w in ["código", "python", "javascript", "función", "bug", "error"]):
            return "code"
        if any(w in t for w in ["docker", "kubernetes", "servidor", "deploy", "nginx"]):
            return "devops"
        if any(w in t for w in ["base de datos", "sql", "postgres", "mongodb"]):
            return "database"
        if any(w in t for w in ["arquitectura", "architecture", "diseño", "patrón", "sistema", "microservice"]):
            return "architecture"
        return "general"


from app.memory.normalize import trace_methods as _trace  # noqa: E402

_trace(SemanticMemoryStore, "memoria", ("add_fact", "search", "delete", "clear", "purge", "delete_texts", "undo", "backfill_embeddings", "select_model"))
