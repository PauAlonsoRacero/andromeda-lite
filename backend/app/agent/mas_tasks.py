"""agent/mas_tasks.py — MAS-02: repositorio de tareas del equipo con leases y fencing (maestro §5.1).

Fuente de verdad transaccional (SQLite vía core.db.open_db, BEGIN IMMEDIATE). Estados:
  pending → claimed → running → produced → verified → integrated        (blocked/failed/cancelled/unknown aparte)
`produced` NO es completo: solo `verified` (y luego `integrated`) cuentan como dependencia cumplida.

  · Reclamo atómico: una sola transacción comprueba dependencias, recursos propios (ownership) y concurrencia, sube `fence_version`
    y concede el lease. El token de fencing es esa versión: un resultado con token viejo se rechaza (y se guarda como evidencia tardía).
  · Lite = UN LLM activo → `max_active=1` por defecto: todo el trabajo es secuencial; el valor es configurable para Pro.
  · Lease vencido ⇒ `unknown` (no se reasigna a ciegas): `reconcile()` decide tras comprobar ejecución/efectos externos.
  · `integrate` es idempotente: una tarea se integra UNA vez aunque llegue dos veces (reintento, resultado tardío).
Límite conocido: el candado es el de SQLite (varios procesos del mismo equipo); no hay coordinación entre equipos.

NEW-96 (recuperación por paso, idempotencia y reconciliación), sobre el MISMO repositorio:
  · Identidad: `run_id`/`step_id` estables, `attempt_id` distinto por intento (sube con el fence), `project`, `input_digest`
    (SHA-256 del JSON canónico de la entrada) y `policy_revision`.
  · Journal de intención (`effects`): `begin_effect` escribe la intención ANTES del efecto externo con una idempotency key estable
    (run+step+digest: la misma en todos los intentos; se pasa al servicio). Confirmado ⇒ `skip` (cero doble envío). Intención sin
    cerrar ⇒ `unknown` y reconciliación (`EffectUncertain`); solo lo declarado `idempotent` se reintenta. `finish_effect` anota la
    verdad aunque llegue de un worker con token viejo (marcada `late`) pero NO avanza la tarea.
  · Una tarea con efectos inciertos no vuelve a `pending`: primero `reconcile_effect` (confirmed | not_applied).
  · Aprobaciones durables ligadas a (input_digest, policy_revision): sobreviven a la caída, no a un cambio; morir esperando ≠ aprobado.
  · `revoke` invalida la reanudación (fence nuevo, lease fuera, aprobaciones sin valor); `can_resume` comprueba revocación,
    política y snapshot. No se guardan handles vivos (procesos, sockets): solo ids y referencias.
  · `cleanup` idempotente: se marca hecho solo al terminar; un crash a mitad se repite (la función debe ser idempotente).
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

STATUSES = ("pending", "claimed", "running", "produced", "verified", "integrated", "blocked", "failed", "cancelled", "unknown")
ACTIVE = ("claimed", "running")
DONE_DEPS = ("verified", "integrated")
HOLDING = ("claimed", "running", "produced", "verified", "unknown")      # siguen reteniendo sus recursos hasta integrarse o cerrarse
DEFAULT_TTL = 60.0

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks(
  id TEXT PRIMARY KEY, run_id TEXT NOT NULL, base_snapshot TEXT, attempt_id TEXT, fence_version INTEGER NOT NULL DEFAULT 0,
  deps TEXT NOT NULL DEFAULT '[]', owned_resources TEXT NOT NULL DEFAULT '[]', status TEXT NOT NULL DEFAULT 'pending',
  lease_owner TEXT, lease_expiry REAL, budget TEXT NOT NULL DEFAULT '{}', result_ref TEXT, seq INTEGER, updated REAL);
CREATE TABLE IF NOT EXISTS task_events(
  n INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, kind TEXT NOT NULL, owner TEXT, fence INTEGER, detail TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS integrations(task_id TEXT PRIMARY KEY, fence INTEGER, result_ref TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS effects(
  idem_key TEXT PRIMARY KEY, task_id TEXT NOT NULL, step_id TEXT, attempt_id TEXT, fence INTEGER, kind TEXT, idempotent INTEGER,
  state TEXT NOT NULL, result_ref TEXT, late INTEGER NOT NULL DEFAULT 0, ts REAL, updated REAL);
CREATE TABLE IF NOT EXISTS approvals(
  task_id TEXT NOT NULL, input_digest TEXT, policy_revision TEXT, decision INTEGER NOT NULL, ts REAL,
  PRIMARY KEY(task_id, input_digest, policy_revision));
CREATE TABLE IF NOT EXISTS cleanups(task_id TEXT NOT NULL, key TEXT NOT NULL, state TEXT NOT NULL, ts REAL, PRIMARY KEY(task_id, key));
CREATE TABLE IF NOT EXISTS run_budgets(run_id TEXT PRIMARY KEY, limits TEXT NOT NULL, ts REAL);
CREATE TABLE IF NOT EXISTS run_charges(
  key TEXT PRIMARY KEY, run_id TEXT NOT NULL, reserved TEXT NOT NULL, measured TEXT, state TEXT NOT NULL, ts REAL, updated REAL);
"""
# NEW-96: columnas añadidas a `tasks` (migración aditiva: bases ya creadas se amplían al abrir; nada se reescribe)
_NEW_COLS = (("step_id", "TEXT"), ("project", "TEXT"), ("input_digest", "TEXT"), ("policy_revision", "TEXT"),
             ("revoked", "INTEGER NOT NULL DEFAULT 0"))
EFFECT_STATES = ("intent", "confirmed", "failed", "not_applied", "unknown")


def input_digest(obj) -> str:
    """SHA-256 del JSON canónico (claves ordenadas, UTF-8). Solo la huella se guarda: nunca la entrada."""
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
                          .encode("utf-8")).hexdigest()


def idempotency_key(run_id: str, step_id: str, digest: str | None) -> str:
    """Clave estable del efecto de un paso: la MISMA en todos los intentos (se pasa al servicio externo para que deduplique)."""
    return hashlib.sha256(f"{run_id}\x00{step_id}\x00{digest or ''}".encode()).hexdigest()[:32]


def approval_args_hash(tool: str, args) -> str:
    """AND-103/AND-04: huella de LA acción aprobada (herramienta + argumentos canónicos). Cambiar un argumento cambia la huella."""
    return input_digest([tool, args])


def approval_effect_key(run_id: str, approval_id: str, tool: str, args) -> str:
    """AND-103: clave de idempotencia del efecto de una acción aprobada; la MISMA tras reiniciar y reanudar (ToolEffectJournal /
    servicio externo deduplican por ella, de modo que una aprobación se ejecuta una sola vez)."""
    return idempotency_key(run_id, f"approval:{approval_id}", approval_args_hash(tool, args))


class TaskError(Exception):
    pass


class LeaseError(TaskError):
    """Resultado/heartbeat con token de fencing viejo, dueño distinto o lease vencido."""


class EffectUncertain(TaskError):
    """NEW-96: hay una intención de efecto sin resultado: puede haberse aplicado. Reconciliar antes de repetir."""


class BudgetExhausted(TaskError):
    """NEW-83: el presupuesto GLOBAL del run no admite esta reserva."""


@dataclass(frozen=True)
class Claim:
    task_id: str
    owner: str
    fence: int
    expires: float
    attempt_id: str
    base_snapshot: str | None


def _overlap(a: list[str], b: list[str]) -> bool:
    """¿Se pisan dos conjuntos de recursos? Un prefijo de carpeta cubre lo de dentro."""
    def norm(x):
        return str(x).replace("\\", "/").strip("/")
    for x in map(norm, a):
        for y in map(norm, b):
            if x == y or x.startswith(y + "/") or y.startswith(x + "/") or "" in (x, y):
                return True
    return False


class TaskRepository:
    def __init__(self, path: str | Path, *, max_active: int = 1, clock=time.time) -> None:
        from app.core.db import open_db
        self.path, self.max_active, self._now = str(path), max(1, int(max_active)), clock
        self._lock = threading.RLock()
        self._db = open_db(self.path, check_same_thread=False)
        self._db.isolation_level = None                       # transacciones manuales (BEGIN IMMEDIATE)
        self._db.executescript(_SCHEMA)
        have = {r[1] for r in self._db.execute("PRAGMA table_info(tasks)")}
        for col, decl in _NEW_COLS:
            if col not in have:
                self._db.execute(f"ALTER TABLE tasks ADD COLUMN {col} {decl}")      # nosec B608 — nombres fijos de _NEW_COLS

    def close(self) -> None:
        self._db.close()

    # ── transacción ─────────────────────────────────────────────────────────
    def _tx(self):
        repo = self

        class _T:
            def __enter__(self):
                repo._lock.acquire()
                try:
                    repo._db.execute("BEGIN IMMEDIATE")
                except BaseException:
                    repo._lock.release()
                    raise
                return repo._db

            def __exit__(self, et, ev, tb):
                try:
                    repo._db.execute("ROLLBACK" if et else "COMMIT")
                finally:
                    repo._lock.release()
                return False
        return _T()

    def _event(self, db, task_id, kind, owner=None, fence=None, detail=None) -> None:
        db.execute("INSERT INTO task_events(task_id,kind,owner,fence,detail,ts) VALUES(?,?,?,?,?,?)",
                   (task_id, kind, owner, fence, (json.dumps(detail, default=str)[:500] if detail is not None else None), self._now()))

    def _row(self, db, task_id):
        r = db.execute("SELECT id,run_id,status,fence_version,lease_owner,lease_expiry,deps,owned_resources,result_ref,base_snapshot,attempt_id "
                       "FROM tasks WHERE id=?", (task_id,)).fetchone()
        if r is None:
            raise TaskError(f"tarea desconocida: {task_id}")
        return r

    # ── alta y consulta ─────────────────────────────────────────────────────
    def add_task(self, task_id: str, run_id: str, *, deps=(), owned_resources=(), base_snapshot: str | None = None,
                 budget: dict | None = None, step_id: str | None = None, project: str | None = None,
                 input_digest: str | None = None, policy_revision: str | None = None) -> None:
        deps = list(deps)
        if task_id in deps:
            raise TaskError("una tarea no puede depender de sí misma")
        with self._tx() as db:
            for d in deps:
                if db.execute("SELECT 1 FROM tasks WHERE id=? AND run_id=?", (d, run_id)).fetchone() is None:
                    raise TaskError(f"dependencia desconocida: {d}")           # solo hacia atrás ⇒ no hay ciclos posibles
            n = (db.execute("SELECT COALESCE(MAX(seq),0)+1 FROM tasks").fetchone()[0])
            try:
                db.execute("INSERT INTO tasks(id,run_id,base_snapshot,deps,owned_resources,budget,seq,updated,step_id,project,"
                           "input_digest,policy_revision) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                           (task_id, run_id, base_snapshot, json.dumps(deps), json.dumps([str(x) for x in owned_resources]),
                            json.dumps(budget or {}), n, self._now(), step_id or task_id, project, input_digest, policy_revision))
            except sqlite3.IntegrityError as exc:
                raise TaskError(f"tarea duplicada: {task_id}") from exc

    def get(self, task_id: str) -> dict:
        with self._lock:
            r = self._row(self._db, task_id)
            x = self._db.execute("SELECT step_id,project,input_digest,policy_revision,revoked FROM tasks WHERE id=?", (task_id,)).fetchone()
        return {"id": r[0], "run_id": r[1], "status": r[2], "fence": r[3], "lease_owner": r[4], "lease_expiry": r[5],
                "deps": json.loads(r[6]), "owned_resources": json.loads(r[7]), "result_ref": r[8], "base_snapshot": r[9], "attempt_id": r[10],
                "step_id": x[0] or task_id, "project": x[1], "input_digest": x[2], "policy_revision": x[3], "revoked": bool(x[4])}

    def events(self, task_id: str) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT kind,owner,fence,detail,ts FROM task_events WHERE task_id=? ORDER BY n", (task_id,)).fetchall()
        return [{"kind": k, "owner": o, "fence": f, "detail": d, "ts": t} for k, o, f, d, t in rows]

    def integrations(self) -> list[str]:
        with self._lock:
            return [r[0] for r in self._db.execute("SELECT task_id FROM integrations ORDER BY ts, task_id")]

    # ── reclamo y ciclo de vida ─────────────────────────────────────────────
    def claim(self, owner: str, *, run_id: str | None = None, ttl: float = DEFAULT_TTL, task_id: str | None = None) -> Claim | None:
        """Reclama la siguiente tarea elegible. None si no hay (dependencias sin verificar, recursos ocupados o ya hay trabajo activo)."""
        if not owner:
            raise TaskError("owner vacío")
        now = self._now()
        with self._tx() as db:
            if run_id:
                activos = db.execute("SELECT COUNT(*) FROM tasks WHERE status IN ('claimed','running') AND lease_expiry>=? AND run_id=?",
                                     (now, run_id)).fetchone()[0]
            else:
                activos = db.execute("SELECT COUNT(*) FROM tasks WHERE status IN ('claimed','running') AND lease_expiry>=?", (now,)).fetchone()[0]
            if activos >= self.max_active:
                return None
            holding = [json.loads(r[1]) for r in db.execute("SELECT status,owned_resources FROM tasks") if r[0] in HOLDING]
            if run_id:
                cand = db.execute("SELECT id,deps,owned_resources,fence_version,base_snapshot FROM tasks WHERE status='pending' AND run_id=? ORDER BY seq",
                                  (run_id,)).fetchall()
            else:
                cand = db.execute("SELECT id,deps,owned_resources,fence_version,base_snapshot FROM tasks WHERE status='pending' ORDER BY seq").fetchall()
            for tid, deps, owned, fence, snap in cand:
                if task_id is not None and tid != task_id:
                    continue                                     # reclamo por id: una tarea huérfana más antigua no lo bloquea
                deps, owned = json.loads(deps), json.loads(owned)
                if not all((r := db.execute("SELECT status FROM tasks WHERE id=?", (d,)).fetchone()) and r[0] in DONE_DEPS for d in deps):
                    continue
                if any(_overlap(owned, h) for h in holding):
                    continue                                     # ownership: no se escribe sobre recursos de otra tarea viva
                f = fence + 1
                attempt = f"{tid}#{f}"
                cur = db.execute("UPDATE tasks SET status='claimed', lease_owner=?, lease_expiry=?, fence_version=?, attempt_id=?, updated=? "
                                 "WHERE id=? AND status='pending' AND fence_version=?", (owner, now + ttl, f, attempt, now, tid, fence))
                if cur.rowcount != 1:
                    continue
                self._event(db, tid, "claim", owner, f)
                return Claim(tid, owner, f, now + ttl, attempt, snap)
        return None

    def _check_lease(self, db, task_id, owner, fence, allowed):
        r = self._row(db, task_id)
        status, cur_fence, cur_owner, expiry = r[2], r[3], r[4], r[5]
        if cur_fence != fence or cur_owner != owner:
            raise LeaseError("token de fencing o dueño obsoletos")
        if status not in allowed:
            raise LeaseError(f"estado {status} no admite esta operación")
        if expiry is None or expiry < self._now():
            raise LeaseError("lease vencido")
        return r

    def start(self, task_id: str, owner: str, fence: int) -> None:
        with self._tx() as db:
            self._check_lease(db, task_id, owner, fence, ("claimed",))
            db.execute("UPDATE tasks SET status='running', updated=? WHERE id=?", (self._now(), task_id))
            self._event(db, task_id, "start", owner, fence)

    def heartbeat(self, task_id: str, owner: str, fence: int, ttl: float = DEFAULT_TTL) -> float:
        with self._tx() as db:
            self._check_lease(db, task_id, owner, fence, ACTIVE)
            exp = self._now() + ttl
            db.execute("UPDATE tasks SET lease_expiry=?, updated=? WHERE id=?", (exp, self._now(), task_id))
            return exp

    def submit(self, task_id: str, owner: str, fence: int, result_ref: str) -> None:
        """Entrega un resultado (`produced`, aún NO completo). Con token viejo/lease vencido: se rechaza y queda como evidencia tardía."""
        with self._tx() as db:
            try:
                self._check_lease(db, task_id, owner, fence, ACTIVE)
            except LeaseError as exc:
                self._event(db, task_id, "late_result", owner, fence, {"ref": str(result_ref)[:200], "why": str(exc)})
                db.execute("COMMIT")                              # la evidencia tardía se conserva aunque se rechace
                db.execute("BEGIN IMMEDIATE")
                raise
            db.execute("UPDATE tasks SET status='produced', result_ref=?, updated=? WHERE id=?", (str(result_ref), self._now(), task_id))
            self._event(db, task_id, "produced", owner, fence, {"ref": str(result_ref)[:200]})

    def verify(self, task_id: str, ok: bool, verifier: str) -> str:
        """Un VERIFICADOR distinto del productor decide: produced → verified | failed."""
        with self._tx() as db:
            r = self._row(db, task_id)
            if r[2] != "produced":
                raise TaskError(f"solo se verifica lo `produced` (estado: {r[2]})")
            if verifier and verifier == r[4]:
                raise TaskError("el productor no puede verificar su propio resultado")
            st = "verified" if ok else "failed"
            db.execute("UPDATE tasks SET status=?, updated=? WHERE id=?", (st, self._now(), task_id))
            self._event(db, task_id, st, verifier, r[3])
            return st

    def integrate(self, task_id: str, fence: int) -> bool:
        """verified → integrated, UNA vez. True si esta llamada integró; False si ya estaba integrada. Token viejo ⇒ LeaseError."""
        with self._tx() as db:
            r = self._row(db, task_id)
            if r[3] != fence:
                raise LeaseError("token de fencing obsoleto: no se integra")
            if r[2] == "integrated":
                return False
            if r[2] != "verified":
                raise TaskError(f"solo se integra lo verificado (estado: {r[2]})")
            db.execute("INSERT INTO integrations(task_id,fence,result_ref,ts) VALUES(?,?,?,?)", (task_id, fence, r[8], self._now()))
            db.execute("UPDATE tasks SET status='integrated', lease_owner=NULL, lease_expiry=NULL, updated=? WHERE id=?", (self._now(), task_id))
            self._event(db, task_id, "integrated", None, fence)
            return True

    def fail(self, task_id: str, owner: str, fence: int, reason: str = "") -> None:
        with self._tx() as db:
            self._check_lease(db, task_id, owner, fence, ACTIVE)
            db.execute("UPDATE tasks SET status='failed', updated=? WHERE id=?", (self._now(), task_id))
            self._event(db, task_id, "failed", owner, fence, {"reason": reason[:200]})

    def cancel(self, task_id: str) -> None:
        with self._tx() as db:
            r = self._row(db, task_id)
            if r[2] in ("integrated", "cancelled"):
                raise TaskError(f"no se cancela una tarea {r[2]}")
            db.execute("UPDATE tasks SET status='cancelled', updated=? WHERE id=?", (self._now(), task_id))
            self._event(db, task_id, "cancelled", None, r[3])

    def cancel_run(self, run_id: str) -> list[str]:
        """NEW-39: cancelación en cascada de un run (sala/equipo). Cancela lo no terminado, sube el fence (un resultado tardío con el
        token anterior se rechaza) y suelta los leases. Lo integrado o ya cerrado no se toca. Devuelve los ids cancelados."""
        with self._tx() as db:
            ids = [r[0] for r in db.execute("SELECT id FROM tasks WHERE run_id=? AND status NOT IN ('integrated','cancelled','failed')",
                                            (run_id,))]
            for t in ids:
                db.execute("UPDATE tasks SET status='cancelled', fence_version=fence_version+1, lease_owner=NULL, lease_expiry=NULL, updated=? "
                           "WHERE id=?", (self._now(), t))
                self._event(db, t, "cancelled", None, None, {"why": "run cancelado"})
            return ids

    def by_run(self, run_id: str) -> list[dict]:
        with self._lock:
            ids = [r[0] for r in self._db.execute("SELECT id FROM tasks WHERE run_id=? ORDER BY seq", (run_id,))]
        return [self.get(i) for i in ids]

    # ── caída y recuperación ────────────────────────────────────────────────
    def expire_leases(self) -> list[str]:
        """Leases vencidos → `unknown` (no `pending`): puede haber efectos a medias; se reconcilia antes de reasignar."""
        with self._tx() as db:
            ids = [r[0] for r in db.execute("SELECT id FROM tasks WHERE status IN ('claimed','running') AND lease_expiry<?", (self._now(),))]
            for t in ids:
                db.execute("UPDATE tasks SET status='unknown', updated=? WHERE id=?", (self._now(), t))
                db.execute("UPDATE effects SET state='unknown', updated=? WHERE task_id=? AND state='intent'", (self._now(), t))
                self._event(db, t, "unknown", None, None, {"why": "lease vencido"})
            return ids

    def reconcile(self, task_id: str, outcome: str, result_ref: str | None = None) -> str:
        """Tras comprobar qué pasó de verdad: not_started → pending (se podrá reclamar con fence nuevo) · produced · failed."""
        mapa = {"not_started": "pending", "produced": "produced", "failed": "failed"}
        if outcome not in mapa:
            raise TaskError("outcome: not_started|produced|failed")
        with self._tx() as db:
            r = self._row(db, task_id)
            if r[2] != "unknown":
                raise TaskError(f"solo se reconcilia lo `unknown` (estado: {r[2]})")
            if outcome == "not_started" and db.execute("SELECT 1 FROM effects WHERE task_id=? AND state IN ('intent','unknown')",
                                                       (task_id,)).fetchone():
                raise TaskError("hay efectos inciertos: reconcilia cada efecto (reconcile_effect) antes de reabrir la tarea")
            if outcome == "produced" and not result_ref:
                raise TaskError("produced exige result_ref")
            db.execute("UPDATE tasks SET status=?, result_ref=COALESCE(?,result_ref), lease_owner=NULL, lease_expiry=NULL, updated=? WHERE id=?",
                       (mapa[outcome], result_ref, self._now(), task_id))
            self._event(db, task_id, f"reconciled:{outcome}", None, r[3])
            return mapa[outcome]

    # ── NEW-96: journal de intención, aprobaciones, revocación y cleanup ──────────────────────────────────────────
    def _meta(self, db, task_id):
        return db.execute("SELECT run_id,step_id,input_digest,policy_revision,revoked,attempt_id FROM tasks WHERE id=?", (task_id,)).fetchone()

    def begin_effect(self, task_id: str, owner: str, fence: int, *, kind: str, idempotent: bool = False) -> dict:
        """Escribe la INTENCIÓN antes del efecto externo. {'action': 'execute'|'skip', 'idem_key', ['result_ref']}.
        `skip`: ya confirmado (no se repite). Intención previa sin cerrar en un efecto no idempotente ⇒ EffectUncertain."""
        with self._tx() as db:
            self._check_lease(db, task_id, owner, fence, ACTIVE)
            run_id, step_id, dig, _pol, revoked, attempt = self._meta(db, task_id)
            if revoked:
                raise LeaseError("tarea revocada")
            key = idempotency_key(run_id, step_id or task_id, dig)
            now = self._now()
            e = db.execute("SELECT state,result_ref FROM effects WHERE idem_key=?", (key,)).fetchone()
            if e and e[0] == "confirmed":
                self._event(db, task_id, "effect_skip", owner, fence, {"kind": kind})
                return {"action": "skip", "idem_key": key, "result_ref": e[1]}
            if e and e[0] in ("intent", "unknown") and not idempotent:
                db.execute("UPDATE effects SET state='unknown', updated=? WHERE idem_key=?", (now, key))
                self._event(db, task_id, "effect_uncertain", owner, fence, {"kind": kind})
                db.execute("COMMIT")                                  # el estado `unknown` se conserva aunque se lance
                db.execute("BEGIN IMMEDIATE")
                raise EffectUncertain("efecto previo sin resultado: reconcilia antes de repetir")
            if e:
                db.execute("UPDATE effects SET state='intent', attempt_id=?, fence=?, kind=?, idempotent=?, late=0, updated=? WHERE idem_key=?",
                           (attempt, fence, kind, int(bool(idempotent)), now, key))
            else:
                db.execute("INSERT INTO effects(idem_key,task_id,step_id,attempt_id,fence,kind,idempotent,state,ts,updated) "
                           "VALUES(?,?,?,?,?,?,?,'intent',?,?)", (key, task_id, step_id, attempt, fence, kind, int(bool(idempotent)), now, now))
            self._event(db, task_id, "effect_intent", owner, fence, {"kind": kind})
            return {"action": "execute", "idem_key": key}

    def finish_effect(self, task_id: str, owner: str, fence: int, *, ok: bool, result_ref: str | None = None) -> None:
        """Resultado del efecto: confirmed (ok) | failed (el servicio lo rechazó: confirmado NO aplicado). Se anota SIEMPRE, también
        si el lease venció (`late`): es la verdad del mundo exterior y evita un reenvío. No cambia el estado de la tarea."""
        with self._tx() as db:
            run_id, step_id, dig, *_ = self._meta(db, task_id)
            key = idempotency_key(run_id, step_id or task_id, dig)
            if db.execute("SELECT 1 FROM effects WHERE idem_key=?", (key,)).fetchone() is None:
                raise TaskError("no hay intención registrada para este efecto")
            try:
                self._check_lease(db, task_id, owner, fence, ACTIVE)
                late = 0
            except LeaseError:
                late = 1
            db.execute("UPDATE effects SET state=?, result_ref=?, late=?, updated=? WHERE idem_key=?",
                       ("confirmed" if ok else "failed", None if result_ref is None else str(result_ref)[:200], late, self._now(), key))
            self._event(db, task_id, "effect_" + ("confirmed" if ok else "failed"), owner, fence, {"late": bool(late)})

    def mark_effect_unknown(self, task_id: str, owner: str, fence: int) -> None:
        """AND-07: el efecto salió pero no se sabe si se aplicó (timeout, cancelación, caída tras enviar): `unknown`, nunca reintento
        automático. Se anota aunque el lease haya vencido (es la verdad del mundo exterior)."""
        with self._tx() as db:
            run_id, step_id, dig, *_ = self._meta(db, task_id)
            key = idempotency_key(run_id, step_id or task_id, dig)
            db.execute("UPDATE effects SET state='unknown', updated=? WHERE idem_key=? AND state='intent'", (self._now(), key))
            self._event(db, task_id, "effect_uncertain", owner, fence, {"why": "timeout/cancel"})

    def effect(self, idem_key: str) -> dict | None:
        with self._lock:
            r = self._db.execute("SELECT idem_key,task_id,step_id,attempt_id,fence,kind,idempotent,state,result_ref,late FROM effects "
                                 "WHERE idem_key=?", (idem_key,)).fetchone()
        return None if r is None else {"idem_key": r[0], "task_id": r[1], "step_id": r[2], "attempt_id": r[3], "fence": r[4],
                                       "kind": r[5], "idempotent": bool(r[6]), "state": r[7], "result_ref": r[8], "late": bool(r[9])}

    def uncertain_effects(self, task_id: str | None = None) -> list[dict]:
        """Efectos cuyo resultado se desconoce (intención sin cerrar). Se comprueban en el recurso: nunca se repiten a ciegas."""
        with self._lock:
            if task_id:
                rows = self._db.execute("SELECT idem_key FROM effects WHERE state IN ('unknown','intent') AND task_id=? ORDER BY ts",
                                        (task_id,))
            else:
                rows = self._db.execute("SELECT idem_key FROM effects WHERE state IN ('unknown','intent') ORDER BY ts")
            keys = [r[0] for r in rows]
        return [e for e in (self.effect(k) for k in keys) if e and (e["state"] == "unknown" or self.get(e["task_id"])["status"]
                                                                     not in ACTIVE)]

    def reconcile_effect(self, idem_key: str, outcome: str, result_ref: str | None = None) -> str:
        """Tras comprobar en el servicio (p. ej. por la idempotency key): confirmed | not_applied."""
        if outcome not in ("confirmed", "not_applied"):
            raise TaskError("outcome: confirmed|not_applied")
        with self._tx() as db:
            r = db.execute("SELECT task_id,state FROM effects WHERE idem_key=?", (idem_key,)).fetchone()
            if r is None:
                raise TaskError("efecto desconocido")
            if r[1] not in ("unknown", "intent"):
                raise TaskError(f"el efecto no es incierto (estado: {r[1]})")
            db.execute("UPDATE effects SET state=?, result_ref=COALESCE(?,result_ref), updated=? WHERE idem_key=?",
                       (outcome, result_ref, self._now(), idem_key))
            self._event(db, r[0], f"effect_reconciled:{outcome}")
            return outcome

    def record_approval(self, task_id: str, decision: bool) -> None:
        """Aprobación durable ligada a la entrada y a la política vigentes de la tarea."""
        with self._tx() as db:
            _run, _step, dig, pol, revoked, _a = self._meta(db, task_id)
            if revoked:
                raise TaskError("tarea revocada")
            db.execute("INSERT OR REPLACE INTO approvals(task_id,input_digest,policy_revision,decision,ts) VALUES(?,?,?,?,?)",
                       (task_id, dig, pol, int(bool(decision)), self._now()))
            self._event(db, task_id, "approval", None, None, {"allow": bool(decision)})

    def approval(self, task_id: str) -> bool | None:
        """Decisión válida para la entrada/política ACTUALES, o None (hay que preguntar). Revocada ⇒ None."""
        with self._lock:
            m = self._meta(self._db, task_id)
            if m is None or m[4]:
                return None
            r = self._db.execute("SELECT decision FROM approvals WHERE task_id=? AND input_digest IS ? AND policy_revision IS ?",
                                 (task_id, m[2], m[3])).fetchone()
        return None if r is None else bool(r[0])

    def set_policy_revision(self, task_id: str, revision: str) -> None:
        with self._tx() as db:
            db.execute("UPDATE tasks SET policy_revision=?, updated=? WHERE id=?", (revision, self._now(), task_id))
            self._event(db, task_id, "policy_revision", None, None, {"rev": str(revision)[:64]})

    def revoke(self, *, task_id: str | None = None, run_id: str | None = None, reason: str = "") -> list[str]:
        """Revoca: no se reanuda ni se reclama; fence nuevo (resultados tardíos rechazados), lease fuera, aprobaciones sin valor."""
        if not (task_id or run_id):
            raise TaskError("task_id o run_id")
        with self._tx() as db:
            if task_id:
                ids = [r[0] for r in db.execute("SELECT id FROM tasks WHERE id=?", (task_id,))]
            else:
                ids = [r[0] for r in db.execute("SELECT id FROM tasks WHERE run_id=?", (run_id,))]
            for t in ids:
                db.execute("UPDATE tasks SET revoked=1, fence_version=fence_version+1, lease_owner=NULL, lease_expiry=NULL, "
                           "status=CASE WHEN status IN ('integrated','failed') THEN status ELSE 'cancelled' END, updated=? WHERE id=?",
                           (self._now(), t))
                self._event(db, t, "revoked", None, None, {"why": reason[:200]})
            return ids

    def can_resume(self, task_id: str, *, policy_revision: str | None, base_snapshot: str | None = None) -> tuple[bool, str]:
        """¿Se puede reabrir el paso (y su sandbox)? Solo si no hay revocación y política/snapshot siguen siendo los mismos."""
        t = self.get(task_id)
        if t["revoked"]:
            return False, "tarea revocada"
        if t["status"] in ("integrated", "cancelled", "failed"):
            return False, f"estado {t['status']}"
        if t["policy_revision"] != policy_revision:
            return False, "la política cambió desde el checkpoint"
        if t["base_snapshot"] is not None and t["base_snapshot"] != base_snapshot:
            return False, "el snapshot base cambió"
        return True, ""

    def cleanup(self, task_id: str, key: str, fn) -> bool:
        """Limpieza idempotente: True si esta llamada la completó; False si ya estaba hecha. Si `fn` falla (o el proceso muere),
        no queda marcada y se repite en la próxima llamada: `fn` debe tolerar ejecutarse dos veces."""
        with self._tx() as db:
            r = db.execute("SELECT state FROM cleanups WHERE task_id=? AND key=?", (task_id, key)).fetchone()
            if r and r[0] == "done":
                return False
            db.execute("INSERT OR REPLACE INTO cleanups(task_id,key,state,ts) VALUES(?,?,'started',?)", (task_id, key, self._now()))
        fn()
        with self._tx() as db:
            db.execute("UPDATE cleanups SET state='done', ts=? WHERE task_id=? AND key=?", (self._now(), task_id, key))
            self._event(db, task_id, "cleanup_done", None, None, {"key": key[:64]})
        return True

    # ── NEW-83: presupuesto GLOBAL por run, durable (no se reinicia al reanudar) ─────────────────────────────────
    def open_run_budget(self, run_id: str, limits: dict) -> dict:
        """Fija los límites del run la PRIMERA vez. Al reanudar se conservan los guardados aunque se pidan otros (`ignored`):
        reabrir un run no puede darle presupuesto nuevo. Límites: {nombre: entero ≥ 0} (p. ej. calls, tokens)."""
        lim = {str(k): int(v) for k, v in (limits or {}).items()}
        if any(v < 0 for v in lim.values()):
            raise TaskError("límite negativo")
        with self._tx() as db:
            r = db.execute("SELECT limits FROM run_budgets WHERE run_id=?", (run_id,)).fetchone()
            if r is None:
                db.execute("INSERT INTO run_budgets(run_id,limits,ts) VALUES(?,?,?)", (run_id, json.dumps(lim, sort_keys=True), self._now()))
                return {"limits": lim, "ignored": None}
            stored = json.loads(r[0])
        return {"limits": stored, "ignored": (lim if lim != stored else None)}

    def _spent(self, db, run_id) -> dict:
        tot: dict[str, int] = {}
        for res, meas, st in db.execute("SELECT reserved,measured,state FROM run_charges WHERE run_id=?", (run_id,)):
            src = json.loads(meas) if st == "settled" and meas else json.loads(res)
            for k, v in src.items():
                tot[k] = tot.get(k, 0) + int(v)
        return tot

    def reserve_run(self, run_id: str, key: str, amounts: dict) -> dict:
        """Aparta cupo ANTES de gastar, en una transacción. Idempotente por `key` (la misma reserva no se cobra dos veces). Una
        reserva abierta de un intento que murió sigue contando: lo gastado no vuelve (conservador). BudgetExhausted si no cabe."""
        amt = {str(k): max(0, int(v)) for k, v in (amounts or {}).items()}
        with self._tx() as db:
            r = db.execute("SELECT limits FROM run_budgets WHERE run_id=?", (run_id,)).fetchone()
            if r is None:
                raise TaskError("run sin presupuesto: open_run_budget primero")
            if db.execute("SELECT 1 FROM run_charges WHERE key=?", (key,)).fetchone():
                return {"key": key, "new": False}
            lim, spent = json.loads(r[0]), self._spent(db, run_id)
            for k, v in amt.items():
                if k in lim and spent.get(k, 0) + v > lim[k]:
                    raise BudgetExhausted(f"presupuesto del run agotado: {k} {spent.get(k, 0)}+{v} > {lim[k]}")
            now = self._now()
            db.execute("INSERT INTO run_charges(key,run_id,reserved,state,ts,updated) VALUES(?,?,?,'open',?,?)",
                       (key, run_id, json.dumps(amt, sort_keys=True), now, now))
            return {"key": key, "new": True}

    def settle_run(self, key: str, measured: dict) -> None:
        """Concilia la reserva con lo medido (idempotente: la primera conciliación manda)."""
        with self._tx() as db:
            r = db.execute("SELECT state FROM run_charges WHERE key=?", (key,)).fetchone()
            if r is None:
                raise TaskError("reserva desconocida")
            if r[0] == "settled":
                return
            db.execute("UPDATE run_charges SET measured=?, state='settled', updated=? WHERE key=?",
                       (json.dumps({str(k): max(0, int(v)) for k, v in (measured or {}).items()}, sort_keys=True), self._now(), key))

    def run_budget(self, run_id: str) -> dict:
        with self._lock:
            r = self._db.execute("SELECT limits FROM run_budgets WHERE run_id=?", (run_id,)).fetchone()
            if r is None:
                return {}
            lim, spent = json.loads(r[0]), self._spent(self._db, run_id)
            n_open = self._db.execute("SELECT COUNT(*) FROM run_charges WHERE run_id=? AND state='open'", (run_id,)).fetchone()[0]
        return {"limits": lim, "spent": spent, "remaining": {k: lim[k] - spent.get(k, 0) for k in lim}, "open_reservations": n_open}


REPLAY_SUFFIX = "#replay"      # marca en `effects_done` de una repetición ya consumida (la anota note_effect)


class ToolEffectJournal:
    """AND-07 (alcance mínimo): operation_key + ledger para las herramientas CON EFECTO del bucle del agente.

    `operation_key` = idempotency_key(run_id, "<herramienta>#<ocurrencia>", digest(argumentos)): estable entre intentos y reinicios del
    mismo run. La ocurrencia solo sube cuando la operación se CONFIRMA, así que repetir tras `unknown`/`failed` reutiliza la misma
    clave (y `unknown` bloquea: hay que reconciliar con `reconcile`). Sin `run_id` no hay identidad estable: no se usa.
    Solo guarda huellas y el estado; nunca argumentos ni resultados."""

    OWNER = "agent-loop"

    def __init__(self, repo: TaskRepository, run_id: str, seed_replays=None) -> None:
        import uuid
        self.repo, self.run_id, self._nonce = repo, run_id, uuid.uuid4().hex[:8]
        self._occ: dict[tuple[str, str], int] = {}
        self._n = 0
        # `_occ` vive en memoria; lo que sobrevive a un reinicio son las repeticiones ya «consumidas» (ver `replayed`), que el
        # llamador persiste en el RunStore (`note_effect`) y devuelve aquí como [{"tool","fp"}]: (herramienta, huella[:12]) → nº.
        self._seed: dict[tuple[str, str], int] = {}
        for d in seed_replays or []:
            if isinstance(d, dict) and str(d.get("tool", "")).endswith(REPLAY_SUFFIX):
                k = (str(d["tool"])[:-len(REPLAY_SUFFIX)], str(d.get("fp", ""))[:12])
                self._seed[k] = self._seed.get(k, 0) + 1
        self.on_replay = None                  # callback opcional (name, args) cuando un `skip` consume una repetición

    def _orphans_cancel(self) -> None:
        """Tareas `pending` de este run que dejó un `begin` interrumpido (murió entre `add_task` y `start`): se cancelan."""
        try:
            with self.repo._lock:
                ids = [r[0] for r in self.repo._db.execute(
                    "SELECT id FROM tasks WHERE run_id=? AND status='pending' AND id LIKE ?", (self.run_id, f"{self.run_id}:%"))]
            for i in ids:
                try:
                    self.repo.cancel(i)
                except TaskError:
                    pass
        except Exception:                                 # noqa: BLE001 — limpieza oportunista: nunca rompe la herramienta
            pass

    def begin(self, name: str, args) -> tuple[str, dict]:
        """('execute', h) | ('skip', h). Lanza EffectUncertain si una ejecución previa de ESTA operación quedó sin resultado."""
        dig = input_digest(args)
        occ = self._occ.get((name, dig), 0)
        if (name, dig) not in self._occ:
            occ = self._seed.get((name, dig[:12]), 0)         # repeticiones ya consumidas antes de un reinicio
        self._n += 1
        tid = f"{self.run_id}:{self._nonce}:{self._n}"
        self._orphans_cancel()
        self.repo.add_task(tid, self.run_id, step_id=f"{name}#{occ}", input_digest=dig)
        claim = self.repo.claim(self.OWNER, run_id=self.run_id, ttl=3600.0, task_id=tid)
        if claim is None:
            try:
                self.repo.cancel(tid)
            except TaskError:
                pass
            raise TaskError("no se pudo reclamar el paso del ledger")
        self.repo.start(tid, self.OWNER, claim.fence)
        h = {"task_id": tid, "fence": claim.fence, "k": (name, dig)}
        try:
            r = self.repo.begin_effect(tid, self.OWNER, claim.fence, kind=name, idempotent=False)
        except EffectUncertain:
            h["idem_key"] = idempotency_key(self.run_id, f"{name}#{occ}", dig)
            raise
        h["idem_key"] = r["idem_key"]
        if r["action"] == "skip":
            self._occ[h["k"]] = occ + 1
            if self.on_replay is not None:
                try:
                    self.on_replay(name, args)
                except Exception:                          # noqa: BLE001
                    pass
            return "skip", h
        return "execute", h

    def confirm(self, h: dict, result: str = "") -> None:
        self.repo.finish_effect(h["task_id"], self.OWNER, h["fence"], ok=True, result_ref=f"len={len(result or '')}")
        self._occ[h["k"]] = self._occ.get(h["k"], 0) + 1

    def fail(self, h: dict) -> None:
        self.repo.finish_effect(h["task_id"], self.OWNER, h["fence"], ok=False)

    def unknown(self, h: dict) -> None:
        self.repo.mark_effect_unknown(h["task_id"], self.OWNER, h["fence"])

    def reconcile(self, idem_key: str, outcome: str) -> str:
        return self.repo.reconcile_effect(idem_key, outcome)
