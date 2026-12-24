"""
store.py — Persistencia de traces en SQLite.

Guarda cada TraceRecord en una base de datos SQLite local.
Todas las operaciones son async para no bloquear el event loop de FastAPI.

El schema es simple: una tabla 'traces' con todos los campos del TraceRecord.
Los campos que son listas o dicts se serializan como JSON.

Uso:
    store = TraceStore("data/traces.db")
    await store.init()           # crear tablas si no existen
    await store.save(trace)      # guardar un trace
    records = await store.get_recent(20)  # últimos 20
    stats = await store.get_stats()       # métricas agregadas
"""

from app.core.db import open_db
import functools
import json
import logging
import re
import sqlite3
from pathlib import Path


from app.models.schemas import TraceRecord

logger = logging.getLogger("andromeda.store")


# ── HAR-06: política de trazas ──────────────────────────────────────────────
# Por defecto se guarda la ESTRUCTURA (tiempos, estrategia, especialistas, éxito) y no el CONTENIDO. Los atributos
# de spans cuyo nombre sugiere texto del usuario o del modelo se quitan; los errores pasan por el saneador de rutas y
# secretos siempre, con o sin contenido.
_CONTENT_KEYS = ("prompt", "content", "text", "message", "messages", "query", "input", "output", "answer", "response",
                 "body", "args", "arguments", "result", "snippet", "preview", "title", "path", "url")


def trace_policy() -> dict:
    try:
        from app.config import current
        from app.platform_support.flags import get_flag
        s = current()
        from app.platform_support import flags as _fl
        from app.data import retention as _rt
        permitido, motivo = _rt.trace_content_allowed(_fl._load(s), _rt.load_policy())      # RET-04: el consentimiento caduca
        return {"content": bool(permitido), "content_reason": motivo,
                "limit": max(1, int(getattr(s, "trace_history_limit", 200) or 200)),
                "days": max(0, int(getattr(s, "trace_retention_days", 30) or 0))}
    except Exception:                                       # noqa: BLE001 — falla en seguro: sin contenido
        return {"content": False, "limit": 200, "days": 30}


def _is_content_key(k: str) -> bool:
    k = str(k).lower()
    return any(c == k or k.endswith("_" + c) or k.startswith(c + "_") for c in _CONTENT_KEYS)


# V2-PERF-02: claves cuyo VALOR es secreto aunque no tenga «forma» de clave (una contraseña corta, una cabecera): se omiten siempre,
# también con el contenido activado. Los valores numéricos (p. ej. `tokens`) se conservan: son métricas, no secretos.
_SECRET_KEY = re.compile(r"(^|[_\-.])(password|passwd|pwd|secret|token|authorization|api[_-]?key|apikey|cookie|credential|bearer|"
                         r"private[_-]?key|session)s?($|[_\-.])", re.IGNORECASE)


def _is_secret_key(k: str) -> bool:
    return bool(_SECRET_KEY.search(str(k)))


def _clean_text(s: str) -> str:
    try:
        from app.security.errors import scrub_text
        from app.security.redact import redact_secrets
        return redact_secrets(scrub_text(s))[0]
    except Exception:                                       # noqa: BLE001 — si el saneador falla, no se guarda
        return "[omitido]"


def _clean_attrs(v, keep: bool):
    if isinstance(v, dict):
        return {k: ("[omitido]" if (isinstance(x, (str, list, dict)) and (_is_secret_key(k) or (not keep and _is_content_key(k))))
                    else _clean_attrs(x, keep))
                for k, x in v.items()}
    if isinstance(v, list):
        return [_clean_attrs(x, keep) for x in v]
    if isinstance(v, str):
        return _clean_text(v)
    return v


def sanitize(rec: dict, *, keep_content: bool = False) -> dict:
    """Devuelve una copia apta para guardar o exportar. Nunca lanza."""
    out = dict(rec)
    out["prompt_preview"] = _clean_text(str(rec.get("prompt_preview") or "")[:100]) if keep_content else ""
    out["error"] = _clean_text(str(rec["error"]))[:500] if rec.get("error") else rec.get("error")
    out["routing_reasoning"] = _clean_text(str(rec.get("routing_reasoning") or ""))[:300] if keep_content else ""
    spans = rec.get("spans") or []
    if isinstance(spans, str):
        try:
            spans = json.loads(spans)
        except (json.JSONDecodeError, TypeError):
            spans = []
    out["spans"] = _clean_attrs(spans, keep_content)
    return out


def _apply_retention(conn, *, limit: int, days: int) -> None:
    if days:
        from datetime import datetime, timedelta, timezone
        corte = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        conn.execute("DELETE FROM traces WHERE timestamp < ?", (corte,))
    conn.execute("DELETE FROM traces WHERE trace_id NOT IN (SELECT trace_id FROM traces ORDER BY timestamp DESC LIMIT ?)",
                 (int(limit),))


class TraceStore:
    """
    Almacén de traces en SQLite con operaciones async.

    SQLite es perfecto para Fase 0: sin configuración, sin servidor,
    sin dependencias externas. En Fase 1 se migra a PostgreSQL si
    la carga lo justifica.
    """

    def __init__(self, db_path: str) -> None:
        """
        Args:
            db_path: Ruta al archivo SQLite (ej: "data/traces.db")
                     Se crea automáticamente si no existe.
        """
        self.db_path = db_path
        # Asegurar que el directorio existe
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)

    async def init(self) -> None:
        """
        Crea las tablas si no existen.
        Debe llamarse al arranque del servidor (en el lifespan de FastAPI).
        """
        # SQLite no es async nativamente, usamos run_in_executor para no bloquear
        import asyncio
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, self._create_tables)
        logger.info(f"TraceStore inicializado en '{self.db_path}'")

    def _create_tables(self) -> None:
        """Crea el schema de la base de datos."""
        conn = open_db(self.db_path)
        conn.execute("PRAGMA journal_mode=WAL")  # WAL: mejor rendimiento en concurrent writes
        conn.execute("""
            CREATE TABLE IF NOT EXISTS traces (
                trace_id            TEXT PRIMARY KEY,
                request_id          TEXT NOT NULL,
                timestamp           TEXT NOT NULL,
                prompt_preview      TEXT DEFAULT '',
                strategy            TEXT DEFAULT '',
                strategy_effective  TEXT DEFAULT '',
                specialists_used    TEXT DEFAULT '[]',  -- JSON array
                degraded            INTEGER DEFAULT 0,   -- SQLite no tiene BOOLEAN
                degradation_reason  TEXT,
                latency_ms          REAL DEFAULT 0,
                ttft_ms             REAL DEFAULT 0,
                hardware_tier       INTEGER DEFAULT 1,
                vram_free_gb        REAL DEFAULT 0,
                policy_applied      TEXT DEFAULT '',
                classifier_source   TEXT DEFAULT 'keywords',
                classifier_confidence REAL DEFAULT 0,
                routing_reasoning   TEXT DEFAULT '',
                success             INTEGER NOT NULL,    -- 0 o 1
                error               TEXT,
                spans               TEXT DEFAULT '[]',   -- JSON array
                created_at          TEXT NOT NULL DEFAULT (datetime('now'))
            )
        """)
        # Índices para las consultas más frecuentes
        conn.execute("CREATE INDEX IF NOT EXISTS idx_timestamp ON traces(timestamp DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_request_id ON traces(request_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_success ON traces(success)")
        conn.commit()
        conn.close()

    async def save(self, trace: TraceRecord) -> None:
        """
        Guarda un TraceRecord en la base de datos.
        Operación async — no bloquea el event loop.

        Si hay un error al guardar, lo registra en el log pero
        NO lanza excepción (la observabilidad no debe romper el sistema).
        """
        import asyncio
        loop = asyncio.get_event_loop()
        try:
            from app.observability import diagnostics as _dg
            # Incógnito (contextvar de la petición): se lee AQUÍ, en el contexto de la petición, porque el hilo del executor no lo hereda.
            await loop.run_in_executor(None, functools.partial(self._insert_trace, trace, incognito=_dg._incognito.get()))
        except Exception as exc:
            # La observabilidad falla silenciosamente — el sistema sigue operando
            logger.error(f"Error al guardar trace {trace.trace_id}: {exc}")

    def _insert_trace(self, trace: TraceRecord, *, incognito: bool = False) -> None:
        """Inserción síncrona en SQLite (ejecutada en thread pool). HAR-06: saneada antes de tocar el disco; en incógnito, sin contenido."""
        pol = trace_policy()
        rec = sanitize(trace.model_dump(), keep_content=pol["content"] and not incognito)
        conn = open_db(self.db_path)
        try:
            conn.execute("""
                INSERT OR REPLACE INTO traces (
                    trace_id, request_id, timestamp, prompt_preview,
                    strategy, strategy_effective, specialists_used,
                    degraded, degradation_reason, latency_ms, ttft_ms,
                    hardware_tier, vram_free_gb, policy_applied,
                    classifier_source, classifier_confidence,
                    routing_reasoning, success, error, spans
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                trace.trace_id,
                trace.request_id,
                trace.timestamp,
                rec["prompt_preview"],
                _clean_text(str(trace.strategy or "")),
                _clean_text(str(trace.strategy_effective or "")),
                json.dumps([_clean_text(str(x)) for x in (trace.specialists_used or [])]),
                int(trace.degraded),
                _clean_text(str(trace.degradation_reason or ""))[:300],
                trace.latency_ms,
                trace.ttft_ms,
                trace.hardware_tier,
                trace.vram_free_gb,
                trace.policy_applied,
                trace.classifier_source,
                trace.classifier_confidence,
                rec["routing_reasoning"],
                int(trace.success),
                rec["error"],
                json.dumps(rec["spans"]),
            ))
            conn.commit()

            # Mantener solo los últimos N traces (rotación automática)
            _apply_retention(conn, limit=pol["limit"], days=pol["days"])
            conn.commit()
        finally:
            conn.close()

    async def get_recent(self, limit: int = 20) -> list[dict]:
        """
        Retorna los últimos N traces ordenados por timestamp descendente.

        Args:
            limit: Número máximo de traces a retornar (default 20)

        Returns:
            Lista de dicts con los datos de cada trace
        """
        import asyncio
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, self._fetch_recent, limit)

    def _fetch_recent(self, limit: int) -> list[dict]:
        """Consulta síncrona a SQLite."""
        conn = open_db(self.db_path)
        conn.row_factory = sqlite3.Row  # Permite acceder por nombre de columna
        try:
            cursor = conn.execute("""
                SELECT * FROM traces
                ORDER BY timestamp DESC
                LIMIT ?
            """, (limit,))
            rows = cursor.fetchall()
            return [self._row_to_dict(row) for row in rows]
        finally:
            conn.close()

    async def get_by_request_id(self, request_id: str) -> dict | None:
        """
        Busca el trace de un request específico por su request_id.

        Returns:
            Dict del trace o None si no existe
        """
        import asyncio
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, self._fetch_by_request, request_id)

    def _fetch_by_request(self, request_id: str) -> dict | None:
        conn = open_db(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            cursor = conn.execute(
                "SELECT * FROM traces WHERE request_id = ? LIMIT 1",
                (request_id,)
            )
            row = cursor.fetchone()
            return self._row_to_dict(row) if row else None
        finally:
            conn.close()

    async def get_stats(self) -> dict:
        """
        Calcula estadísticas agregadas para el endpoint /api/traces/metrics.

        Returns:
            Dict con: total_requests, success_rate, avg_latency_ms,
                      p95_latency_ms, most_used_strategy, degradation_rate,
                      specialist_distribution, strategy_distribution
        """
        import asyncio
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, self._calculate_stats)

    def _calculate_stats(self) -> dict:
        conn = open_db(self.db_path)
        try:
            # Total y success rate
            total = conn.execute("SELECT COUNT(*) FROM traces").fetchone()[0]
            if total == 0:
                return {"total_requests": 0, "message": "Sin traces aún"}

            successful = conn.execute("SELECT COUNT(*) FROM traces WHERE success=1").fetchone()[0]

            # Latencias
            latencies = [
                row[0] for row in
                conn.execute("SELECT latency_ms FROM traces WHERE latency_ms > 0 ORDER BY latency_ms").fetchall()
            ]
            avg_latency = sum(latencies) / len(latencies) if latencies else 0
            p95_idx = int(len(latencies) * 0.95)
            p95_latency = latencies[p95_idx] if latencies else 0

            # Estrategia más usada
            strategy_row = conn.execute("""
                SELECT strategy_effective, COUNT(*) as cnt
                FROM traces
                GROUP BY strategy_effective
                ORDER BY cnt DESC
                LIMIT 1
            """).fetchone()

            # Degradaciones
            degraded = conn.execute("SELECT COUNT(*) FROM traces WHERE degraded=1").fetchone()[0]

            # Distribución de estrategias
            strategy_rows = conn.execute("""
                SELECT strategy_effective, COUNT(*) as cnt
                FROM traces
                GROUP BY strategy_effective
            """).fetchall()

            # Distribución de especialistas (parseando el JSON de specialists_used)
            all_specialists_rows = conn.execute(
                "SELECT specialists_used FROM traces"
            ).fetchall()
            specialist_counts: dict = {}
            for row in all_specialists_rows:
                try:
                    specs = json.loads(row[0] or "[]")
                    for s in specs:
                        specialist_counts[s] = specialist_counts.get(s, 0) + 1
                except (json.JSONDecodeError, TypeError):
                    pass

            return {
                "total_requests": total,
                "success_rate_pct": round(successful / total * 100, 1),
                "avg_latency_ms": round(avg_latency, 0),
                "p95_latency_ms": round(p95_latency, 0),
                "degradation_rate_pct": round(degraded / total * 100, 1),
                "most_used_strategy": strategy_row[0] if strategy_row else "N/A",
                "strategy_distribution": {row[0]: row[1] for row in strategy_rows},
                "specialist_distribution": specialist_counts,
            }
        finally:
            conn.close()

    def _row_to_dict(self, row: sqlite3.Row) -> dict:
        """Convierte una fila SQLite a dict, deserializando los campos JSON."""
        d = dict(row)
        # Deserializar campos JSON
        for field in ("specialists_used", "spans"):
            if d.get(field):
                try:
                    d[field] = json.loads(d[field])
                except (json.JSONDecodeError, TypeError):
                    d[field] = []
        # Convertir 0/1 a bool
        d["degraded"] = bool(d.get("degraded", 0))
        d["success"] = bool(d.get("success", 1))
        return d

    async def search_traces(self, query: str, limit: int = 20) -> list[dict]:
        """Busca traces por texto en prompt_preview o specialist."""
        conn = open_db(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            q = f"%{query.lower()}%"
            cursor = conn.execute("""
                SELECT request_id, prompt_preview, strategy_effective,
                       specialists_used, latency_ms, success, timestamp
                FROM traces
                WHERE LOWER(prompt_preview) LIKE ? OR LOWER(strategy_effective) LIKE ?
                ORDER BY timestamp DESC LIMIT ?
            """, (q, q, limit))
            return [dict(r) for r in cursor.fetchall()]
        finally:
            conn.close()
