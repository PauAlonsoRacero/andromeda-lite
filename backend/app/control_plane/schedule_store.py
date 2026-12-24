"""Tareas programadas (1.3): un prompt que se ejecuta solo, a una hora o cada cierto tiempo, MIENTRAS la app está abierta.

Diseño deliberadamente conservador (nadie está mirando cuando se ejecutan):
  · una sola llamada al modelo local, SIN herramientas, SIN memoria y SIN red: no puede tocar archivos ni gastar nada;
  · el resultado se guarda en la propia tarea (texto, hora, estado) y el usuario decide si lo convierte en conversación;
  · de una en una, con tiempo máximo; si la app estaba cerrada no se «recupera» lo perdido (salvo las de una vez, que se
    ejecutan una sola vez al abrir si no pasó más de un día);
  · límites: 20 tareas, prompt ≤ 4000 car., intervalo ≥ 15 min;
  · vigilancia: ventana horaria opcional (fuera de ella no se ejecuta, se aplaza a su inicio) y reintentos con espera
    creciente (5 y 20 min, como mucho 2) cuando falla o agota el tiempo. Nunca en ráfaga: de una en una, y tras suspender
    el equipo una tarea vencida se ejecuta UNA vez y la siguiente se calcula desde ese momento.
  · por defecto no hay herramientas, así que no hay nada que aprobar. Una tarea puede pedir herramientas de lectura
    («read») o de escritura («act»); la escritura solo funciona mientras dure una concesión con caducidad que el usuario
    da por adelantado (ver core/schedule_agent.py). Editar la tarea revoca la concesión.
La hora es la del equipo (hora local), igual que la ve el usuario.
"""
from __future__ import annotations

import json
import re
import threading
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.core.db import open_db

KINDS = ("daily", "weekly", "monthly", "interval", "once")
MAX_TASKS = 20
MAX_PROMPT = 4000
MAX_TITLE = 80
MIN_INTERVAL_MIN = 15
MAX_INTERVAL_MIN = 60 * 24 * 7
MAX_OUTPUT = 20_000
ONCE_GRACE = timedelta(days=1)
MAX_RETRIES = 2
RETRY_DELAYS_MIN = (5, 20)
MISSED_GRACE_MIN = 10          # CC-12: más tarde que esto = ejecución «perdida» (equipo suspendido) y manda la política `missed`
MAX_EXPIRES_DAYS = 365
MISSED_POLICIES = ("skip", "run_once", "propose", "skip_late")
_HHMM = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


class ScheduleError(ValueError):
    """Datos de tarea no válidos (el texto se muestra tal cual al usuario)."""


def validate(data: dict, *, partial: bool = False) -> dict:
    """Normaliza y valida los campos de una tarea. Con partial=True solo los presentes."""
    out: dict = {}
    if not partial or "title" in data:
        title = str(data.get("title") or "").strip()
        if not title:
            raise ScheduleError("falta el título")
        out["title"] = title[:MAX_TITLE]
    if not partial or "prompt" in data:
        prompt = data.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            raise ScheduleError("falta el prompt")
        if len(prompt) > MAX_PROMPT:
            raise ScheduleError(f"el prompt admite {MAX_PROMPT} caracteres")
        out["prompt"] = prompt.strip()
    if not partial or "kind" in data:
        kind = data.get("kind")
        if kind not in KINDS:
            raise ScheduleError("tipo no válido")
        out["kind"] = kind
    kind = out.get("kind") or data.get("kind")
    if not partial or "at" in data:
        at = data.get("at")
        if kind in ("daily", "weekly", "monthly"):
            if not isinstance(at, str) or not _HHMM.match(at):
                raise ScheduleError("hora no válida (HH:MM)")
        elif kind == "once":
            try:
                datetime.fromisoformat(str(at))
            except ValueError as exc:
                raise ScheduleError("fecha y hora no válidas") from exc
        else:
            at = None
        out["at"] = at
    if not partial or "days" in data:
        days = data.get("days") or []
        if kind == "weekly":
            if (not isinstance(days, list) or not days or any(not isinstance(d, int) or isinstance(d, bool) or not 0 <= d <= 6 for d in days)):
                raise ScheduleError("elige al menos un día (0 = lunes … 6 = domingo)")
            days = sorted(set(days))
        elif kind == "monthly":
            if not isinstance(days, list) or len(days) != 1 or type(days[0]) is not int or not 1 <= days[0] <= 31:
                raise ScheduleError("elige un día del mes de 1 a 31")
        else:
            days = []
        out["days"] = days
    if not partial or "every_min" in data:
        every = data.get("every_min")
        if kind == "interval":
            if not isinstance(every, int) or isinstance(every, bool) or not MIN_INTERVAL_MIN <= every <= MAX_INTERVAL_MIN:
                raise ScheduleError(f"el intervalo va de {MIN_INTERVAL_MIN} min a 7 días")
        else:
            every = None
        out["every_min"] = every
    if "enabled" in data:
        out["enabled"] = 1 if data["enabled"] else 0
    elif not partial:
        out["enabled"] = 1
    if not partial or "window_from" in data or "window_to" in data:
        wf, wt = data.get("window_from") or None, data.get("window_to") or None
        if (wf is None) != (wt is None):
            raise ScheduleError("la ventana necesita hora de inicio y de fin")
        if wf is not None:
            if not (isinstance(wf, str) and _HHMM.match(wf) and isinstance(wt, str) and _HHMM.match(wt)):
                raise ScheduleError("ventana no válida (HH:MM)")
            if wf == wt:
                raise ScheduleError("la ventana no puede empezar y acabar a la vez")
        out["window_from"], out["window_to"] = wf, wt
    if not partial or "tools" in data:
        tools = data.get("tools") or "none"
        if tools not in ("none", "read", "act"):
            raise ScheduleError("herramientas no válidas (none, read, act)")
        out["tools"] = tools
    if "model" in data:
        m = data.get("model")
        out["model"] = m.strip()[:120] if isinstance(m, str) and m.strip() else None
    if not partial or "tz" in data:                          # P68: zona horaria explícita (IANA) o la del equipo
        tz = data.get("tz") or None
        if tz:
            try:
                from zoneinfo import ZoneInfo
                ZoneInfo(str(tz))
            except Exception as exc:                         # noqa: BLE001
                raise ScheduleError(f"zona horaria no válida: {tz}") from exc
        out["tz"] = tz
    if not partial or "missed" in data:                      # P68: qué hacer con lo que se perdió con la app cerrada
        mi = data.get("missed") or "skip"
        if mi not in MISSED_POLICIES:
            raise ScheduleError("missed debe ser skip, run_once, propose o skip_late")
        out["missed"] = mi
    if not partial or "expires_days" in data:                # CC-12: caducidad opcional de las periódicas (None = no caduca)
        ed = data.get("expires_days")
        if ed is not None and (isinstance(ed, bool) or not isinstance(ed, int) or not 1 <= ed <= MAX_EXPIRES_DAYS):
            raise ScheduleError(f"la caducidad va de 1 a {MAX_EXPIRES_DAYS} días")
        out["expires_days"] = ed
    if not partial:
        from app.memory.projects import _ID_OK
        pid = data.get("project_id")
        team = data.get("require_team", False)
        if pid is not None and (not isinstance(pid, str) or not _ID_OK.fullmatch(pid)):
            raise ScheduleError("project_id inválido")
        if not isinstance(team, bool) or (team and not pid):
            raise ScheduleError("require_team requiere un proyecto y un booleano")
        out.update(project_id=pid, require_team=team)
    return out


def next_run(task: dict, now: datetime) -> datetime | None:
    """Próxima ejecución estrictamente posterior a `now` (None si ya no habrá más)."""
    kind = task["kind"]
    if kind == "interval":
        base = datetime.fromisoformat(task["last_run"]) if task.get("last_run") else now
        nxt = base + timedelta(minutes=task["every_min"])
        return nxt if nxt > now else now + timedelta(minutes=task["every_min"])
    if kind == "once":
        when = datetime.fromisoformat(task["at"])
        if task.get("last_run"):
            return None
        return when if when > now or now - when <= ONCE_GRACE else None
    h, m = (int(x) for x in task["at"].split(":"))
    if task.get("tz"):
        return _next_run_tz(task, now, h, m)
    for add in range(0, 63 if kind == "monthly" else 8):
        cand = (now + timedelta(days=add)).replace(hour=h, minute=m, second=0, microsecond=0)
        if cand <= now:
            continue
        if kind == "monthly" and cand.day not in task["days"]:
            continue
        if kind == "weekly" and cand.weekday() not in task["days"]:
            continue
        return cand
    return None


def _next_run_tz(task: dict, now: datetime, h: int, m: int) -> datetime | None:
    """P68: hora de pared en la zona de la tarea. Cambio de hora: una hora que NO existe (adelanto) se mueve a la
    primera válida; una que se repite (retraso) se ejecuta UNA vez (la primera, fold=0). Devuelve hora local naive del
    equipo (el formato del almacén)."""
    from zoneinfo import ZoneInfo
    z = ZoneInfo(task["tz"])
    ahora_z = now.astimezone(z) if now.tzinfo else now.astimezone().astimezone(z)
    for add in range(0, 63 if task["kind"] == "monthly" else 9):
        d = (ahora_z + timedelta(days=add)).date()
        cand = datetime(d.year, d.month, d.day, h, m, tzinfo=z, fold=0)
        if cand.astimezone(timezone.utc).astimezone(z).replace(tzinfo=None) != cand.replace(tzinfo=None):
            cand = cand.astimezone(timezone.utc).astimezone(z)    # no existe: se desplaza el hueco (02:30 → 03:30)
        if cand <= ahora_z:
            continue
        if task["kind"] == "monthly" and cand.day not in task["days"]:
            continue
        if task["kind"] == "weekly" and cand.weekday() not in task["days"]:
            continue
        local = cand.astimezone()                             # zona del equipo
        return local.replace(tzinfo=None) if not now.tzinfo else local
    return None


def in_window(task: dict, dt: datetime) -> bool:
    """¿Está `dt` dentro de la ventana horaria de la tarea? Sin ventana, siempre. Admite ventanas que cruzan la medianoche."""
    f, t = task.get("window_from"), task.get("window_to")
    if not f or not t:
        return True
    cur = dt.strftime("%H:%M")
    return (f <= cur < t) if f < t else (cur >= f or cur < t)


def next_window_start(task: dict, dt: datetime) -> datetime:
    h, m = (int(x) for x in task["window_from"].split(":"))
    cand = dt.replace(hour=h, minute=m, second=0, microsecond=0)
    return cand if cand > dt else cand + timedelta(days=1)


_COLS = ("id", "title", "prompt", "kind", "at", "days", "every_min", "enabled", "model", "next_run",
         "last_run", "last_status", "last_output", "last_ms", "created_at", "attempts", "window_from", "window_to", "tools", "grant_until", "version", "tz", "missed",
         "last_occurrence", "expires_at", "missed_count", "project_id", "require_team")


class ScheduleStore:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self._lock = threading.Lock()
        with self._conn() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS schedules(
                id TEXT PRIMARY KEY, title TEXT NOT NULL, prompt TEXT NOT NULL, kind TEXT NOT NULL, at TEXT,
                days TEXT NOT NULL DEFAULT '[]', every_min INTEGER, enabled INTEGER NOT NULL DEFAULT 1, model TEXT,
                next_run TEXT, last_run TEXT, last_status TEXT, last_output TEXT, last_ms INTEGER, created_at TEXT NOT NULL)""")
            have = {r[1] for r in c.execute("PRAGMA table_info(schedules)")}
            for col, ddl in (("attempts", "INTEGER NOT NULL DEFAULT 0"), ("window_from", "TEXT"), ("window_to", "TEXT"),
                             ("tools", "TEXT NOT NULL DEFAULT 'none'"), ("grant_until", "TEXT"),
                             ("version", "INTEGER NOT NULL DEFAULT 1"), ("tz", "TEXT"), ("missed", "TEXT NOT NULL DEFAULT 'skip'"),
                             ("project_id", "TEXT"), ("require_team", "INTEGER NOT NULL DEFAULT 0"),
                             ("last_occurrence", "TEXT"), ("expires_at", "TEXT"), ("missed_count", "INTEGER NOT NULL DEFAULT 0")):
                if col not in have:                      # bases creadas antes de la vigilancia
                    c.execute(f"ALTER TABLE schedules ADD COLUMN {col} {ddl}")

    def _conn(self):
        return open_db(self.db_path)

    @staticmethod
    def _row(r) -> dict:
        d = dict(zip(_COLS, r, strict=True))
        d["require_team"] = bool(d["require_team"])
        d["days"] = json.loads(d["days"] or "[]")
        d["enabled"] = bool(d["enabled"])
        return d

    def list(self) -> list[dict]:
        with self._lock, self._conn() as c:
            return [self._row(r) for r in c.execute(f"SELECT {','.join(_COLS)} FROM schedules ORDER BY created_at")]  # nosec B608 — _COLS es una constante interna

    def get(self, sid: str) -> dict | None:
        with self._lock, self._conn() as c:
            r = c.execute(f"SELECT {','.join(_COLS)} FROM schedules WHERE id=?", (sid,)).fetchone()  # nosec B608 — _COLS es una constante interna
        return self._row(r) if r else None

    def create(self, data: dict, now: datetime) -> dict:
        v = validate(data)
        with self._lock, self._conn() as c:
            if c.execute("SELECT COUNT(*) FROM schedules").fetchone()[0] >= MAX_TASKS:
                raise ScheduleError(f"máximo {MAX_TASKS} tareas")
            sid = uuid.uuid4().hex[:12]
            task = {**v, "id": sid, "last_run": None}
            nxt = next_run(task, now) if v["enabled"] else None
            exp = (now + timedelta(days=v["expires_days"])).isoformat() if v.get("expires_days") and v["kind"] != "once" else None
            c.execute("INSERT INTO schedules(id,title,prompt,kind,at,days,every_min,enabled,model,next_run,created_at,window_from,window_to,tools,tz,missed,expires_at,project_id,require_team) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (sid, v["title"], v["prompt"], v["kind"], v["at"], json.dumps(v["days"]), v["every_min"], v["enabled"],
                       v.get("model"), nxt.isoformat() if nxt else None, now.isoformat(), v.get("window_from"), v.get("window_to"), v.get("tools", "none"),
                       v.get("tz"), v.get("missed", "skip"), exp, v["project_id"], v["require_team"]))
        return self.get(sid)

    def update(self, sid: str, data: dict, now: datetime) -> dict | None:
        cur = self.get(sid)
        if not cur:
            return None
        merged = {**{k: cur[k] for k in ("title", "prompt", "kind", "at", "days", "every_min", "model", "window_from", "window_to", "tools",
                                         "tz", "missed")}, "enabled": cur["enabled"]}
        merged.update({k: v for k, v in data.items() if k in merged})
        v = validate(merged)
        task = {**cur, **v, "enabled": bool(v["enabled"])}
        nxt = next_run(task, now) if task["enabled"] else None
        with self._lock, self._conn() as c:
            cambia = any(v.get(k) != cur.get(k) for k in ("prompt", "tools", "kind", "at", "days", "every_min", "model", "tz"))
            c.execute("UPDATE schedules SET title=?,prompt=?,kind=?,at=?,days=?,every_min=?,enabled=?,model=?,next_run=?,window_from=?,window_to=?,tools=?,"
                      "tz=?,missed=?,version=version+? WHERE id=?",
                      (v["title"], v["prompt"], v["kind"], v["at"], json.dumps(v["days"]), v["every_min"], v["enabled"],
                       v.get("model"), nxt.isoformat() if nxt else None, v.get("window_from"), v.get("window_to"), v["tools"],
                       v.get("tz"), v.get("missed", "skip"), 1 if cambia else 0, sid))
            if cambia or v["tools"] != "act":
                c.execute("UPDATE schedules SET grant_until=NULL WHERE id=?", (sid,))     # editar la tarea revoca la concesión
        return self.get(sid)

    def grant(self, sid: str, minutes: int, now: datetime) -> dict | None:
        """Concede escritura durante `minutes` (solo tareas con tools=act). None si no existe."""
        from app.control_plane.schedule_agent import MAX_GRANT_MIN, MIN_GRANT_MIN
        t = self.get(sid)
        if not t:
            return None
        if t["tools"] != "act":
            raise ScheduleError("la tarea no pide herramientas de escritura")
        if isinstance(minutes, bool) or not isinstance(minutes, int) or not MIN_GRANT_MIN <= minutes <= MAX_GRANT_MIN:
            raise ScheduleError(f"la concesión va de {MIN_GRANT_MIN} min a 24 h")
        with self._lock, self._conn() as c:
            c.execute("UPDATE schedules SET grant_until=? WHERE id=?", ((now + timedelta(minutes=minutes)).isoformat(), sid))
        return self.get(sid)

    def revoke(self, sid: str) -> dict | None:
        if not self.get(sid):
            return None
        with self._lock, self._conn() as c:
            c.execute("UPDATE schedules SET grant_until=NULL WHERE id=?", (sid,))
        return self.get(sid)

    def delete(self, sid: str) -> bool:
        with self._lock, self._conn() as c:
            return c.execute("DELETE FROM schedules WHERE id=?", (sid,)).rowcount > 0

    def record(self, sid: str, *, status: str, output: str, ms: int, now: datetime) -> None:
        """Guarda el resultado de una ejecución y calcula la siguiente."""
        task = self.get(sid)
        if not task:
            return
        task["last_run"] = now.isoformat()
        nxt = next_run(task, now) if task["enabled"] else None
        enabled = 0 if task["kind"] == "once" else int(task["enabled"])       # una vez: se apaga tras ejecutarse
        with self._lock, self._conn() as c:
            c.execute("UPDATE schedules SET last_run=?, last_status=?, last_output=?, last_ms=?, next_run=?, enabled=?, attempts=0 WHERE id=?",
                      (now.isoformat(), status, (output or "")[:MAX_OUTPUT], ms, nxt.isoformat() if nxt else None, enabled, sid))

    def defer(self, sid: str, *, status: str, output: str, ms: int, now: datetime, delay_min: int) -> None:
        """Un fallo con reintentos pendientes: se vuelve a intentar dentro de `delay_min`, sin contar como ejecución."""
        with self._lock, self._conn() as c:
            c.execute("UPDATE schedules SET last_status=?, last_output=?, last_ms=?, next_run=?, attempts=attempts+1 WHERE id=?",
                      ("retrying", f"{status}: {output}"[:MAX_OUTPUT], ms, (now + timedelta(minutes=delay_min)).isoformat(), sid))

    def claim(self, task: dict) -> str | None:
        """P68: identidad de ocurrencia «id:versión:hora prevista». Se reclama de forma atómica: una ocurrencia ya
        reclamada (reinicio, suspensión, doble bucle) no se vuelve a ejecutar. Devuelve el id o None si era duplicada."""
        occ = f"{task['id']}:{task.get('version', 1)}:{task.get('next_run')}"
        with self._lock, self._conn() as c:
            n = c.execute("UPDATE schedules SET last_occurrence=? WHERE id=? AND (last_occurrence IS NULL OR last_occurrence != ?)",
                          (occ, task["id"], occ)).rowcount
        return occ if n else None

    def _mark(self, sid: str, *, status: str, output: str, nxt: datetime | None, enabled: int | None = None, add_missed: int = 0) -> None:
        with self._lock, self._conn() as c:
            c.execute("UPDATE schedules SET last_status=?, last_output=?, next_run=?, missed_count=missed_count+?" + (", enabled=?" if enabled is not None else "")  # nosec B608 (solo la cláusula es dinámica; los valores van por "?")
                      + " WHERE id=?", (status, output, nxt.isoformat() if nxt else None, add_missed, *(([enabled]) if enabled is not None else []), sid))

    def _set_next(self, sid: str, nxt: datetime) -> None:
        with self._lock, self._conn() as c:
            c.execute("UPDATE schedules SET next_run=? WHERE id=?", (nxt.isoformat(), sid))

    def due(self, now: datetime) -> list[dict]:
        out = []
        for t in self.list():
            if not (t["enabled"] and t["next_run"] and datetime.fromisoformat(t["next_run"]) <= now):
                continue
            if t.get("expires_at") and datetime.fromisoformat(t["expires_at"]) <= now:      # CC-12: caducada: se apaga y se dice, no se ejecuta
                self._mark(t["id"], enabled=0, status="expired", output="la programación caducó; vuelve a activarla si la sigues necesitando", nxt=None)
                continue
            late = now - datetime.fromisoformat(t["next_run"])
            if t["kind"] != "once" and late > timedelta(minutes=MISSED_GRACE_MIN) and t.get("missed") in ("propose", "skip_late"):
                lost = max(1, int(late / timedelta(minutes=t["every_min"]))) if t["kind"] == "interval" and t.get("every_min") else 1
                nxt = next_run(t, now)
                self._mark(t["id"], status="missed" if t["missed"] == "propose" else "skipped_missed", nxt=nxt, add_missed=lost,
                           output=(f"se perdieron {lost} ejecución(es) con el equipo suspendido o la app parada; "
                                   + ("ejecútala ahora si la necesitas" if t["missed"] == "propose" else "no se recuperan")))
                continue
            if not in_window(t, now):                       # fuera de su ventana: se aplaza a su inicio, no se ejecuta
                self._set_next(t["id"], next_window_start(t, now))
                continue
            out.append(t)
        return out

    def realign(self, now: datetime) -> None:
        """Al arrancar: recalcula la próxima ejecución de cada tarea activa sin «recuperar» lo que pasó con la app cerrada."""
        for t in self.list():
            if not t["enabled"] or t.get("attempts"):        # un reintento pendiente se conserva: se ejecuta una vez
                continue
            perdida = t.get("next_run") and datetime.fromisoformat(t["next_run"]) <= now
            if perdida and t.get("missed") == "run_once" and t["kind"] != "once":
                with self._lock, self._conn() as c:                    # P68: lo perdido con la app cerrada, UNA vez
                    c.execute("UPDATE schedules SET next_run=? WHERE id=?", (now.isoformat(), t["id"]))
                continue
            nxt = next_run(t, now)
            if t["kind"] == "once" and nxt is not None and nxt <= now:
                nxt = now                                                         # las de una vez, pendientes: ahora
            with self._lock, self._conn() as c:
                c.execute("UPDATE schedules SET next_run=? WHERE id=?", (nxt.isoformat() if nxt else None, t["id"]))


Runner = Callable[[dict], Awaitable[str]]


class Scheduler:
    """Bucle que cada `tick_s` segundos ejecuta, de una en una, las tareas vencidas."""

    def __init__(self, store: ScheduleStore, runner: Runner, *, clock: Callable[[], datetime] = datetime.now, timeout_s: float = 600.0,
                 before_realign: Callable[[ScheduleStore, datetime], None] | None = None):
        self.store, self.runner, self.clock, self.timeout_s = store, runner, clock, timeout_s
        self.before_realign = before_realign          # PMN-015: el coordinador cuenta lo perdido ANTES de que `realign` mueva `next_run`
        self.running: str | None = None

    async def run_task(self, task: dict) -> dict:
        import asyncio
        import time
        if self.running is not None:                               # P68: sin solapamientos
            return task
        if self.store.claim(task) is None:                         # P68: ocurrencia ya ejecutada → no se repite
            return self.store.get(task["id"]) or task
        self.running = task["id"]
        t0 = time.perf_counter()
        status, out = "ok", ""
        try:
            out = await asyncio.wait_for(self.runner(task), timeout=self.timeout_s)
            if not (out or "").strip():
                status, out = "empty", ""
        except asyncio.TimeoutError:
            status, out = "timeout", ""
        except asyncio.CancelledError:
            raise
        except Exception as exc:                                  # noqa: BLE001
            from app.execution.folder_lease import FolderBusy
            if isinstance(exc, FolderBusy):                       # ACC-03: otra tarea escribe en la carpeta → esta ejecución se salta
                status, out = "skipped_busy", "la carpeta tenía otra tarea que escribía: esta ejecución se ha saltado"
            else:
                status, out = "error", f"{type(exc).__name__}: {exc}"[:300]
        finally:
            self.running = None
        ms, ahora = int((time.perf_counter() - t0) * 1000), self.clock()
        intentos = int(task.get("attempts") or 0)
        # P68: una tarea con herramientas de ESCRITURA no se reintenta sola: el efecto pudo producirse a medias
        if status in ("error", "timeout") and intentos < MAX_RETRIES and task.get("tools") != "act":
            self.store.defer(task["id"], status=status, output=out, ms=ms, now=ahora, delay_min=RETRY_DELAYS_MIN[intentos])
        else:
            self.store.record(task["id"], status=status, output=out, ms=ms, now=ahora)
        return self.store.get(task["id"])

    async def tick(self) -> int:
        n = 0
        try:                                                       # PMN-025: con el equipo suspendido no se lanza nada (queda vencido y sale al reanudar)
            from app.core.power_policy import POLICY
            if POLICY.background_blocked("schedule", user_initiated=False) == "suspendido":
                return 0
        except Exception:                                          # noqa: BLE001 — sin política: se comporta como siempre
            pass
        for t in self.store.due(self.clock()):
            await self.run_task(t)
            n += 1
        return n

    async def loop(self, tick_s: float = 30.0) -> None:
        import asyncio
        import logging
        log = logging.getLogger("andromeda.schedules")
        if self.before_realign is not None:
            try:
                self.before_realign(self.store, self.clock())
            except Exception as exc:                              # noqa: BLE001 — un gancho roto no impide arrancar el bucle
                log.warning("tarea programada (gancho de arranque): %s", exc)
        self.store.realign(self.clock())
        while True:
            try:
                await self.tick()
                await asyncio.sleep(tick_s)
            except asyncio.CancelledError:
                break
            except Exception as exc:                              # noqa: BLE001
                log.warning("tarea programada: %s", exc)
                await asyncio.sleep(tick_s)


# ── CC-12: límites y estado visibles ─────────────────────────────────────────────────────────────────────────────────────────
def limits() -> dict:
    """Lo que declara esta implementación (frente a /loop de Claude Code: tope 50, caducidad 30 días, jitter). Sin jitter: las tareas se ejecutan
    de una en una en un solo equipo; sin recuperación de lo perdido salvo `run_once`/`propose`."""
    return {"max_tasks": MAX_TASKS, "min_interval_min": MIN_INTERVAL_MIN, "missed_policies": list(MISSED_POLICIES), "missed_grace_min": MISSED_GRACE_MIN,
            "max_expires_days": MAX_EXPIRES_DAYS, "expires_default_days": None, "jitter": False, "sequential": True}


def public_state(task: dict, now: datetime) -> str:
    """active | paused | retrying | missed | expired | done | expiring (caduca en menos de 24 h)."""
    st = task.get("last_status")
    if st == "expired":
        return "expired"
    if not task.get("enabled"):
        return "done" if task.get("kind") == "once" and task.get("last_run") else "paused"
    if st == "retrying":
        return "retrying"
    if st == "missed":
        return "missed"
    if task.get("expires_at") and datetime.fromisoformat(task["expires_at"]) - now < timedelta(hours=24):
        return "expiring"
    return "active"
