"""store_schema.py — esquema base, migraciones (F60) y reglas de evidencia de la memoria semántica.

DBG-052: extraído de memory/store.py sin cambiar comportamiento. `app.memory.store` lo re-exporta; la lista de migraciones
(`store._migrations()`) sigue en store.py para que se pueda sustituir una migración desde allí (tests de robustez QA-10).
"""
from __future__ import annotations

import json
import logging
import sqlite3

from app.memory import embeddings as emb

logger = logging.getLogger("andromeda.memory")

_BASE_SCHEMA = """
CREATE TABLE IF NOT EXISTS memories (
    id          TEXT PRIMARY KEY,
    content     TEXT NOT NULL,
    embedding   TEXT NOT NULL,
    source      TEXT DEFAULT 'chat',
    category    TEXT DEFAULT 'general',
    importance  REAL DEFAULT 0.5,
    created_at  TEXT NOT NULL,
    accessed_at TEXT,
    access_count INTEGER DEFAULT 0
)"""


# ── migraciones (F60) ───────────────────────────────────────────────────────
def _m1_vectores_blob(conn: sqlite3.Connection) -> None:
    """Vectores JSON (TEXT) → float32 normalizado (BLOB) + esquema por fila."""
    conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
    conn.execute("ALTER TABLE memories ADD COLUMN vec BLOB")
    conn.execute("ALTER TABLE memories ADD COLUMN vec_scheme TEXT")
    fila = conn.execute("SELECT value FROM meta WHERE key='embed_scheme'").fetchone()
    esquema_1x = bool(fila and fila[0] == emb.LEGACY_SCHEME_PREFIX)
    convertidos = 0
    for mid, texto in conn.execute("SELECT id, embedding FROM memories").fetchall():
        try:
            v = json.loads(texto) if texto else []
        except ValueError:
            v = []
        if not v:
            continue
        blob = emb.pack(v)
        # 1.1.x usaba nomic con prefijos (si el meta lo confirma); si no, el vector es de otro modo: se recalculará.
        esquema = emb.scheme_for("nomic-embed-text", len(v)) if esquema_1x else f"legacy-noprefix|{len(v)}"
        conn.execute("UPDATE memories SET vec=?, vec_scheme=?, embedding='' WHERE id=?", (blob, esquema, mid))
        convertidos += 1
    logger.info("memoria: %d vectores convertidos a BLOB float32", convertidos)


def _m2_hechos_y_log(conn: sqlite3.Connection) -> None:
    """Hechos con vigencia y fuente + registro de operaciones deshacibles."""
    for col, tipo in (("valid_from", "TEXT"), ("valid_until", "TEXT"), ("superseded_by", "TEXT"),
                      ("source_ref", "TEXT"), ("origin", "TEXT DEFAULT 'user'"), ("confidence", "REAL")):
        conn.execute(f"ALTER TABLE memories ADD COLUMN {col} {tipo}")           # nombres fijos, sin entrada externa
    conn.execute("CREATE INDEX IF NOT EXISTS idx_valid_until ON memories(valid_until)")
    conn.execute("""CREATE TABLE IF NOT EXISTS memory_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, op TEXT NOT NULL, mem_id TEXT, other_id TEXT,
        detail TEXT, by TEXT DEFAULT 'user', undone INTEGER DEFAULT 0)""")


def _m4_creencia_y_linaje(conn: sqlite3.Connection) -> None:
    """Aditiva y reversible (las columnas nuevas admiten NULL; nada se borra):
      belief        declared | inferred | confirmed | rejected (NULL = se deduce del origen, como antes)
      event_date    fecha DEL HECHO (NULL = desconocida, explícitamente); created_at sigue siendo la fecha de registro
      expires_at    vigencia temporal de una preferencia («esta semana…»); distinta de valid_until (sustituido)
      root_id       raíz de evidencia: original y resúmenes/derivados comparten raíz (no cuentan como fuentes independientes)
      evidence_kind declaration | document | inference | derived | imported
    + memory_evidence: un apoyo por fuente independiente (raíz + tipo), sin texto."""
    for col in ("belief", "event_date", "expires_at", "root_id", "evidence_kind"):
        conn.execute(f"ALTER TABLE memories ADD COLUMN {col} TEXT")            # nombres fijos, sin entrada externa
    conn.execute("UPDATE memories SET root_id=id WHERE root_id IS NULL")
    conn.execute("""CREATE TABLE IF NOT EXISTS memory_evidence (
        id INTEGER PRIMARY KEY AUTOINCREMENT, mem_id TEXT NOT NULL, root TEXT NOT NULL, kind TEXT NOT NULL,
        source_ref TEXT, ts TEXT NOT NULL, UNIQUE(mem_id, root))""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_evidence_mem ON memory_evidence(mem_id)")
    conn.execute("INSERT OR IGNORE INTO memory_evidence (mem_id, root, kind, source_ref, ts) "
                 "SELECT id, CASE WHEN source_ref IS NOT NULL AND source_ref<>'' THEN 'src:'||source_ref "
                 "WHEN COALESCE(origin,'user')='user' THEN 'declaration:user' ELSE id END, "
                 "CASE WHEN COALESCE(origin,'user')='user' THEN 'declaration' "
                 "WHEN origin IN ('web','mcp','file','rag','externo') THEN 'document' ELSE 'inference' END, source_ref, created_at "
                 "FROM memories")


def rollback_m4(conn: sqlite3.Connection) -> None:
    """Deshace la migración 4 a mano (rollback a 1.2 sin NEW-06/19/23/24): quita las columnas y la tabla nuevas y deja
    `user_version` en 3. Los datos de antes no se tocan. Lo rechazado vuelve a ser un dato caducado (valid_until puesto)."""
    conn.execute("DROP TABLE IF EXISTS memory_evidence")
    for col in ("belief", "event_date", "expires_at", "root_id", "evidence_kind"):
        try:
            conn.execute(f"ALTER TABLE memories DROP COLUMN {col}")           # SQLite ≥ 3.35; nombres fijos
        except sqlite3.OperationalError:
            pass
    conn.execute("PRAGMA user_version = 3")
    conn.commit()


INFERRED_ORIGINS = {"ai", "inferred", "inferido", "extractor", "chat-llm", "agent", "consolidador"}


EXTERNAL_ORIGINS = {"web", "mcp", "file", "externo", "rag"}


INDEPENDENT_KINDS = {"declaration", "document"}


def _evidence_root(kind: str, source_ref: str | None, root_id: str | None, fallback: str) -> str:
    """Raíz de una evidencia: la misma fuente → la misma raíz (no suma dos veces). El usuario es UNA fuente: repetir una
    declaración no la hace más cierta; un documento cuenta por su referencia; un derivado cuenta como su original."""
    if root_id:
        return root_id
    if source_ref:
        return f"src:{source_ref}"
    if kind == "declaration":
        return "declaration:user"
    return fallback


def evidence_kind_of(origin: str | None, explicit: str | None = None) -> str:
    """Qué tipo de evidencia aporta un dato según su origen (o el que declare quien lo guarda)."""
    if explicit in ("declaration", "document", "inference", "derived", "imported"):
        return explicit
    o = (origin or "user").lower()
    if o == "user":
        return "declaration"
    if o in EXTERNAL_ORIGINS:
        return "document"
    if o in ("imported", "import"):
        return "imported"
    return "inference"


def belief_of(origin: str | None, belief: str | None) -> str:
    """Estado declarado/inferido/confirmado/rechazado (NEW-24). Sin columna: se deduce del origen."""
    if belief in ("declared", "inferred", "confirmed", "rejected"):
        return belief
    o = (origin or "user").lower()
    return "declared" if o == "user" else "inferred"


def _m3_bloques(conn: sqlite3.Connection) -> None:
    from app.memory.blocks import migration_3
    migration_3(conn)
