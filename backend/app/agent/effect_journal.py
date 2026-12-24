"""effect_journal.py — diario de acciones: se apunta lo que se va a hacer ANTES de hacerlo y, tras un corte, se comprueba antes de repetir.

Cada herramienta que escribe pasa por aquí (AND-07, encendido para todas desde el 24-dic):
  1. Intención: herramienta, huella de los argumentos y, para archivos, cómo están y cómo van a quedar (data/file_evidence.py). Se confirma en
     disco antes de actuar. Si no se puede apuntar, la acción no empieza.
  2. Resultado: hecho (`confirmed`), fallido (`failed`) o desconocido (`unknown`). Una intención sin resultado también es «desconocido».
  3. Al volver: un cambio de archivo se comprueba en el disco (hecho → no se repite; sin empezar → se hace; otra cosa → se pregunta). Una orden
     del terminal, un conector o un servicio no se pueden comprobar: se pregunta siempre y nunca se repiten solos.

Identidad: `operation_key` = idempotency_key(run_id, "<herramienta>#<ocurrencia>", digest(argumentos)). La ocurrencia solo sube cuando la
operación se confirma, así que repetir tras `unknown` o `failed` usa la misma clave. Al reanudar, el run nuevo sigue la CADENA (`chain`) del
cortado: la misma que siguen los pasos guardados (data/turn_log.py), de modo que los dos cuentan lo mismo.

Se guardan rutas y huellas; nunca contenido, órdenes, argumentos ni resultados. En incógnito vive solo en memoria. Se borra con la conversación
o a los 7 días. Apagar: ANDROMEDA_EFFECT_LEDGER=0.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sqlite3
import threading
import time
from pathlib import Path

from app.agent.mas_tasks import EffectUncertain, TaskRepository, idempotency_key, input_digest
from app.data import file_evidence
from app.data.turn_log import _clean, _key as conv_key
from app.execution.tools import ToolError

logger = logging.getLogger("andromeda.effect_journal")

FILE = "agent_effects.db"
RETENTION_DAYS = 7
REPLAY_SUFFIX = "#replay"      # marca en `effects_done` de una repetición ya consumida (la anota note_effect)
KEY = "effect_journal"         # dónde vive en `ctx.extra`: lo comparten el chat, sus agentes y un relevo de modelo
FROM = "effects_from"          # run cuyos pasos se han recuperado (lo deja turn_log.open_turn)
# Solo cambian archivos y siempre a través de `Workspace`: mirando el disco se sabe qué pasó.
FILE_ACTIONS = frozenset({"write_file", "edit_file", "apply_patch", "copy", "move", "delete", "create_document", "create_presentation"})
UNKNOWN, RUNNING = "unknown", "running"
_COLS = (("run_id", "TEXT"), ("chain", "TEXT"), ("conv", "TEXT"), ("digest", "TEXT"), ("detail", "TEXT"), ("seen", "INTEGER NOT NULL DEFAULT 0"))
_LINKS = "CREATE TABLE IF NOT EXISTS effect_links(key TEXT PRIMARY KEY, chain TEXT NOT NULL, conv TEXT, ts REAL)"

NOT_NOTED = ("no se ha hecho nada: antes de cada acción se apunta en el diario y ahora no se puede escribir en él ({why}). Díselo al usuario; "
             "suele ser falta de espacio en el disco o de permisos en la carpeta de datos de Andromeda.")
ALREADY = ("«{name}» NO se ha vuelto a ejecutar (no se repite): consta como aplicada antes de la pausa/reanudación (operation_key {key}). "
           "Si de verdad necesitas repetirla, vuelve a pedirla una vez más con los mismos argumentos.")
CHECKED = ("«{name}» NO se ha vuelto a ejecutar (no se repite): la tarea se cortó a mitad y, comprobado en el disco, el cambio en {target} quedó "
           "hecho. Sigue con el paso siguiente.")
DOUBT = {
    file_evidence.CONFLICT: "resultado INCIERTO: esta acción se cortó a medias y {target} no está ni como antes ni como iba a quedar. Repetirla puede "
                            "pisar cambios posteriores",
    RUNNING: "resultado INCIERTO: el intento anterior superó su plazo y todavía puede estar en marcha. Repetirla ahora puede hacerla dos veces",
    UNKNOWN: "resultado INCIERTO: esta acción ya se empezó una vez, se cortó y no se puede saber si terminó. Repetirla puede hacerla dos veces",
}


def enabled() -> bool:
    return os.environ.get("ANDROMEDA_EFFECT_LEDGER", "").strip().lower() not in ("0", "false", "no", "off")


# ── almacén ──────────────────────────────────────────────────────────────────
_REPOS: dict[str, tuple[TaskRepository, float]] = {}
_REPOS_LOCK = threading.Lock()
_ALIVE: set[str] = set()        # claves cuyo hilo sigue vivo en ESTE proceso: su resultado aún puede cambiar


def _prepare(repo: TaskRepository) -> TaskRepository:
    """Amplía `effects` (migración aditiva, como la de `tasks`)."""
    if getattr(repo, "_effects_ready", False):
        return repo
    with repo._lock:
        have = {r[1] for r in repo._db.execute("PRAGMA table_info(effects)")}
        for col, decl in _COLS:
            if col not in have:
                repo._db.execute(f"ALTER TABLE effects ADD COLUMN {col} {decl}")      # nosec B608 — nombres fijos de _COLS
        repo._db.execute(_LINKS)
        repo._db.execute("CREATE INDEX IF NOT EXISTS effects_chain ON effects(chain)")
        repo._db.execute("PRAGMA synchronous=FULL")             # la intención tiene que sobrevivir también a un corte de luz
    repo._effects_ready = True
    return repo


def _open(path: Path) -> TaskRepository:
    try:
        return _prepare(TaskRepository(path, max_active=100000))
    except sqlite3.OperationalError:                             # sin espacio, sin permiso u ocupada: no está dañada
        raise
    except sqlite3.DatabaseError:                                # dañada: se aparta; un archivo auxiliar roto no puede impedir trabajar
        logger.warning("diario de acciones dañado: se aparta y se empieza otro")
        for suf in ("", "-wal", "-shm"):
            f = path.with_name(path.name + suf)
            if f.exists():
                os.replace(f, path.with_name(f"{path.name}.damaged{suf}"))
        return _prepare(TaskRepository(path, max_active=100000))


def repository(data_dir: Path) -> TaskRepository:
    path = Path(data_dir).resolve() / FILE
    with _REPOS_LOCK:
        repo, pruned = _REPOS.get(str(path), (None, 0.0))
        if repo is None:
            repo = _open(path)
        if time.time() - pruned > 86400:
            _REPOS[str(path)] = (repo, time.time())
            limit = time.time() - RETENTION_DAYS * 86400
            with repo._tx() as db:
                db.execute("DELETE FROM effects WHERE COALESCE(updated, ts)<?", (limit,))
                db.execute("DELETE FROM effect_links WHERE ts<?", (limit,))
                db.execute("DELETE FROM task_events WHERE ts<?", (limit,))
        return repo


def _existing(data_dir: Path) -> TaskRepository | None:
    return repository(data_dir) if (Path(data_dir) / FILE).is_file() else None


def purge(data_dir: Path, conv: str | None = None) -> None:
    """Borra lo apuntado de una conversación (o de todas)."""
    if (repo := _existing(data_dir)) is None:
        return
    with repo._tx() as db:
        for table in ("effects", "effect_links"):
            if conv:
                db.execute(f"DELETE FROM {table} WHERE conv=?", (conv_key(conv),))      # nosec B608 — nombres fijos
            else:
                db.execute(f"DELETE FROM {table}")                                      # nosec B608 — nombres fijos


def _message_key(conv: str, text: str) -> str:
    return "msg:" + input_digest([conv, _clean(text)])


def _chain(repo: TaskRepository, key: str) -> str | None:
    with repo._lock:
        r = repo._db.execute("SELECT chain FROM effect_links WHERE key=?", (key,)).fetchone()
    return r[0] if r else None


def _link(repo: TaskRepository, key: str, chain: str, conv: str) -> None:
    with repo._tx() as db:
        db.execute("INSERT OR REPLACE INTO effect_links(key,chain,conv,ts) VALUES(?,?,?,?)", (key, chain, conv_key(conv), time.time()))


_ROW = "SELECT idem_key,kind,digest,state,detail,ts,run_id,seen FROM effects "


def _row(r) -> dict:
    try:
        detail = json.loads(r[4] or "{}")
    except ValueError:
        detail = {}
    return {"key": r[0], "name": r[1], "digest": r[2], "state": r[3], "target": detail.get("target") or "", "root": detail.get("root") or "",
            "items": detail.get("items") or [], "ts": r[5] or 0.0, "run_id": r[6], "seen": bool(r[7])}


def outcome(row: dict) -> str:
    """Qué pasó con una acción sin resultado: done | not_started | conflict | running | unknown."""
    if row["name"] in FILE_ACTIONS:
        got = file_evidence.overall(row["items"])
        if got == file_evidence.DONE or row["key"] not in _ALIVE:
            return got
    return RUNNING if row["key"] in _ALIVE else UNKNOWN


def changed_since(root: str, ts: float, limit: int = 20) -> list[str]:
    """Archivos de la carpeta modificados desde que empezó la acción: es lo que se puede enseñar de una orden cortada."""
    from types import SimpleNamespace

    from app.execution.tools import _iter_files
    out: list[str] = []
    if not root or not Path(root).is_dir():
        return out
    until = time.monotonic() + 2.0
    for f in _iter_files(SimpleNamespace(root=Path(root))):
        try:
            if f.stat().st_mtime >= ts - 0.01:
                out.append(f.relative_to(root).as_posix())
        except OSError:
            continue
        if len(out) >= limit or time.monotonic() > until:
            break
    return out


# ── diario de una ejecución ──────────────────────────────────────────────────
class ToolEffectJournal:
    OWNER = "agent-loop"

    def __init__(self, repo: TaskRepository, run_id: str, seed_replays=None, *, chain: str = "", conv: str = "", restored: bool = False) -> None:
        self.repo, self.run_id, self.chain, self.conv = _prepare(repo), run_id, chain or run_id, conv_key(conv) if conv else ""
        self._occ: dict[tuple[str, str], int] = {}
        self._open: dict[str, dict] = {}                     # empezadas y sin cerrar en esta ejecución
        self._closed: list[str] = []                         # cerradas desde el último paso guardado
        self.doubts: dict[tuple[str, str], tuple[dict, str]] = {}
        # `_occ` vive en memoria; lo que sobrevive a un reinicio son las repeticiones ya «consumidas» (ver `on_replay`), que el
        # llamador persiste en el RunStore (`note_effect`) y devuelve aquí como [{"tool","fp"}]: (herramienta, huella[:12]) → nº.
        self._seed: dict[tuple[str, str], int] = {}
        for d in seed_replays or []:
            if isinstance(d, dict) and str(d.get("tool", "")).endswith(REPLAY_SUFFIX):
                k = (str(d["tool"])[:-len(REPLAY_SUFFIX)], str(d.get("fp", ""))[:12])
                self._seed[k] = self._seed.get(k, 0) + 1
        self.on_replay = None                                # callback opcional (name, args) cuando un `skip` consume una repetición
        self._before: dict[tuple[str, str], list[dict]] = {}
        for r in self._rows("WHERE chain=? AND run_id<>? AND state IN ('intent','unknown','confirmed') ORDER BY rowid", (self.chain, run_id)):
            if r["state"] == "confirmed" and restored and r["seen"]:
                continue                                     # el modelo ya tiene delante su resultado: volver a pedirla es una decisión nueva
            self._before.setdefault((r["name"], r["digest"]), []).append(r)

    def _rows(self, where: str, params: tuple) -> list[dict]:
        with self.repo._lock:
            return [_row(r) for r in self.repo._db.execute(_ROW + where, params)]      # nosec B608 — `where` son literales de este módulo

    def _slot(self, name: str, dig: str) -> tuple[int, str]:
        occ = self._occ.get((name, dig), self._seed.get((name, dig[:12]), 0))
        while (key := idempotency_key(self.run_id, f"{name}#{occ}", dig)) in self._open:
            occ += 1                                         # la misma acción pedida dos veces a la vez: son dos
        return occ, key

    def find(self, name: str, args, *, external: bool = False) -> dict | None:
        """Lo que consta de ESTA acción y obliga a no hacerla sin más: una sin resultado, o una hecha cuyo resultado no llegó al modelo.
        En un servicio externo basta con que coincida la herramienta: tras un corte, el modelo suele redactar el mismo mensaje de otra forma."""
        dig = input_digest(args)
        found = [*self._before.get((name, dig), []), *self._rows("WHERE idem_key=? AND state IN ('intent','unknown','confirmed')", (self._slot(name, dig)[1],))]
        pending = [r for r in found if r["state"] != "confirmed"]
        if not pending and external:
            pending = [r for (n, _d), rows in self._before.items() if n == name for r in rows if r["state"] != "confirmed"]
        return (pending or found or [None])[-1]

    def settle(self, row: dict, state: str) -> None:
        """Cierra una acción sin resultado con lo comprobado (`confirmed`) o con permiso para repetirla (`not_applied`)."""
        with self.repo._tx() as db:
            db.execute("UPDATE effects SET state=?, updated=? WHERE idem_key=?", (state, time.time(), row["key"]))
        row["state"] = state
        k = (row["name"], row["digest"])
        if state != "confirmed" and k in self._before:
            self._before[k] = [r for r in self._before[k] if r["key"] != row["key"]]

    def begin(self, name: str, args, *, root: str = "") -> tuple[str, dict]:
        """('execute', h) con la intención ya en disco | ('skip', h). Lanza EffectUncertain si una ejecución previa quedó sin resultado."""
        row, dig = self.find(name, args), input_digest(args)
        occ, key = self._slot(name, dig)
        h = {"idem_key": key, "k": (name, dig), "occ": occ, "ran": False, "dropped": False, "detail": {}}
        if row is not None and row["state"] == "confirmed":
            h["idem_key"], h["row"] = row["key"], row
            if self._before.pop((name, dig), None):
                with self.repo._tx() as db:
                    db.execute("UPDATE effects SET seen=1 WHERE idem_key=?", (row["key"],))
            else:
                self._occ[h["k"]] = occ + 1
            if self.on_replay is not None:
                try:
                    self.on_replay(name, args)
                except Exception:                            # noqa: BLE001
                    logger.debug("no se pudo anotar la repetición", exc_info=True)
            return "skip", h
        if row is not None:
            self._set(row["key"], "unknown")
            raise EffectUncertain("efecto previo sin resultado: comprueba antes de repetir")
        a = args if isinstance(args, dict) else {}
        target = str(a.get("path") or a.get("src") or "")[:300]
        h["detail"] = {"target": _clean(target), "root": root, "items": []}
        now = time.time()
        with self.repo._tx() as db:
            db.execute("INSERT INTO effects(idem_key,task_id,step_id,kind,idempotent,state,ts,updated,run_id,chain,conv,digest,detail) "
                       "VALUES(?,?,?,?,0,'intent',?,?,?,?,?,?,?) ON CONFLICT(idem_key) DO UPDATE SET state='intent', ts=excluded.ts, "
                       "updated=excluded.updated, detail=excluded.detail, seen=0",
                       (key, f"{self.run_id}:{name}#{occ}", f"{name}#{occ}", name, now, now, self.run_id, self.chain, self.conv, dig,
                        json.dumps(h["detail"], ensure_ascii=False)))
        self._open[key] = h
        _ALIVE.add(key)
        return "execute", h

    def plan(self, h: dict, item: dict) -> None:
        """Lo anuncia `Workspace` justo antes de tocar cada archivo. Si no se puede apuntar, el archivo no se toca."""
        if _clean(item) != item:                             # la ruta lleva algo con forma de clave: no se guarda y, tras un corte, se pregunta
            item = {"op": "hidden"}
        h["detail"]["items"].append(item)
        try:
            with self.repo._tx() as db:
                db.execute("UPDATE effects SET detail=?, updated=? WHERE idem_key=?",
                           (json.dumps(h["detail"], ensure_ascii=False), time.time(), h["idem_key"]))
        except (sqlite3.Error, OSError) as exc:
            raise ToolError(NOT_NOTED.format(why=exc)) from exc

    def _set(self, key: str, state: str) -> None:
        with self.repo._tx() as db:
            db.execute("UPDATE effects SET state=?, updated=? WHERE idem_key=?", (state, time.time(), key))

    def _close(self, h: dict, state: str) -> None:
        self._open.pop(h["idem_key"], None)
        if state != "unknown" or not h["ran"]:
            _ALIVE.discard(h["idem_key"])
        try:
            self._set(h["idem_key"], state)
        except (sqlite3.Error, OSError):                     # la acción ya terminó: sin resultado escrito queda como «desconocida»
            logger.warning("no se pudo apuntar el resultado de una acción", exc_info=True)
            return
        if state == "confirmed":
            self._closed.append(h["idem_key"])

    def confirm(self, h: dict, result: str = "") -> None:
        self._close(h, "confirmed")
        self._occ[h["k"]] = max(self._occ.get(h["k"], 0), h["occ"] + 1)

    def fail(self, h: dict) -> None:
        self._close(h, "failed")

    def unknown(self, h: dict) -> None:
        self._close(h, "unknown")

    def stopped(self, h: dict) -> None:
        """Se dejó de esperar (plazo, cancelación o error inesperado). Si la herramienta no había empezado, ya no empezará."""
        h["dropped"] = True
        self._close(h, "unknown" if h["ran"] else "failed")

    def reconcile(self, idem_key: str, result: str) -> str:
        return self.repo.reconcile_effect(idem_key, result)

    def seen(self) -> None:
        """Los pasos guardados ya incluyen el resultado de lo cerrado hasta ahora (lo llama turn_log.save)."""
        keys, self._closed = self._closed, []
        if keys:
            try:
                with self.repo._tx() as db:
                    db.executemany("UPDATE effects SET seen=1 WHERE idem_key=?", [(k,) for k in keys])
            except (sqlite3.Error, OSError):
                logger.debug("no se pudo marcar lo ya guardado", exc_info=True)


def run_noted(journal: ToolEffectJournal | None, h: dict | None, work):
    """Ejecuta la herramienta (en su hilo) con su intención ya apuntada."""
    if journal is None or h is None:
        return work()
    h["ran"] = True
    if h["dropped"]:                                         # se dejó de esperar antes de que el hilo arrancara
        h["ran"] = False
        _ALIVE.discard(h["idem_key"])
        raise ToolError("la acción se canceló antes de empezar.")
    try:
        with file_evidence.listening(lambda item: journal.plan(h, item)):
            return work()
    finally:
        _ALIVE.discard(h["idem_key"])


# ── lo que usa el bucle ──────────────────────────────────────────────────────
def active(loop, tool) -> bool:
    return (tool is not None and not tool.read_only and (bool(loop.run_id) or KEY in loop.ctx.extra) and (loop.effect_ledger or enabled()))


def _create(loop, text: str = "") -> ToolEffectJournal:
    repo, source, chain = getattr(loop, "effect_repo", None), loop.ctx.extra.get(FROM), None
    if repo is None and loop.incognito:
        repo = TaskRepository(":memory:")
    elif repo is None:
        from app.platform_support.paths import data_dir
        d = data_dir()
        d.mkdir(parents=True, exist_ok=True)
        repo = repository(d)
        if source:
            chain = _chain(repo, f"run:{source}") or source
        elif text:
            chain = _chain(repo, _message_key(loop.conv_id, text))
        chain = chain or _chain(repo, f"run:{loop.run_id}")
        if chain and chain != loop.run_id:
            _link(repo, f"run:{loop.run_id}", chain, loop.conv_id)
    j = ToolEffectJournal(repo, loop.run_id, seed_replays=loop.effect_seed, chain=chain or "", conv=loop.conv_id, restored=bool(source))
    if loop.effect_sink is not None:
        j.on_replay = lambda n, a: loop.effect_sink(n + REPLAY_SUFFIX, a)       # persiste la repetición consumida
    return j


def of(loop, text: str = "") -> ToolEffectJournal:
    """Diario de esta ejecución. Los agentes que lanza (sin run propio) apuntan en el mismo."""
    j = loop.ctx.extra.get(KEY)
    if j is None or (loop.run_id and j.run_id != loop.run_id):
        j = loop.ctx.extra[KEY] = _create(loop, text)
    return j


async def start(loop, text: str) -> None:
    """Al empezar: si esta ejecución sigue una cortada, enlaza con lo que aquella dejó apuntado."""
    if loop.run_id and (loop.effect_ledger or enabled()):
        try:
            await asyncio.to_thread(of, loop, text)
        except (sqlite3.Error, OSError):                     # se vuelve a intentar, y se explica, en la primera acción que escriba
            logger.warning("no se pudo abrir el diario de acciones", exc_info=True)


def _check(loop, name: str, args, tool) -> tuple[str, dict | None]:
    """(respuesta si ya está hecha, fila) y, si hay que preguntar, la duda queda en `doubts`."""
    j = of(loop)
    row = j.find(name, args, external=bool(tool.external or tool.danger == "network"))
    if row is None:
        return "", None
    if row["state"] == "confirmed":
        _action, h = j.begin(name, args)
        return ALREADY.format(name=name, key=h["idem_key"][:12]), row
    got = outcome(row)
    if got == file_evidence.DONE:
        j.settle(row, "confirmed")
        j.begin(name, args)
        return CHECKED.format(name=name, target=f"«{row['target']}»"), row
    if got == file_evidence.NOT_STARTED:
        j.settle(row, "not_applied")
        return "", None
    if row["state"] == "intent":
        j._set(row["key"], "unknown")
    why = DOUBT[got].format(target=f"«{row['target']}»")
    if got == UNKNOWN and (files := changed_since(row["root"], row["ts"])):
        why += ". Archivos cambiados desde entonces: " + ", ".join(files)
    j.doubts[(name, input_digest(args))] = (row, why)
    return "", row


async def before(loop, name: str, args, tool) -> tuple[str, str]:
    """(respuesta, duda) antes de pedir permiso. Con respuesta no se ejecuta nada: ya estaba hecha. Con duda, decide la persona."""
    if not active(loop, tool):
        return "", ""
    try:
        reply, row = await asyncio.to_thread(_check, loop, name, args, tool)
    except (sqlite3.Error, OSError) as exc:
        return f"Error: «{name}»: " + NOT_NOTED.format(why=exc), ""
    if reply and name in FILE_ACTIONS:                       # cuenta como cambio de esta tarea: se revisa al cerrar y se ve su tarjeta
        loop.mutated = loop._edited = True
        _show(loop, row)
    return reply, doubt(loop, name, args)


def _show(loop, row: dict) -> None:
    from app.execution.tools import note_output
    for i in row["items"]:
        f = Path(i.get("root") or "") / str(i.get("path") or "")
        if i.get("op") in ("write", "move") and f.is_file():
            note_output(loop.ctx, i["path"], f.stat().st_size, op="edited" if i["op"] == "write" and i.get("before") else "created")


def doubt(loop, name: str, args) -> str:
    j = loop.ctx.extra.get(KEY)
    return j.doubts.get((name, input_digest(args)), (None, ""))[1] if j is not None and j.doubts else ""


async def begin(loop, name: str, args) -> tuple[ToolEffectJournal, dict | None, str]:
    """Apunta la intención. (diario, h, respuesta si no hay que ejecutar). ToolError si no se puede apuntar o sigue habiendo duda."""
    def note():
        j = of(loop)
        if (d := j.doubts.pop((name, input_digest(args)), None)) is not None:
            j.settle(d[0], "not_applied")                    # con la duda a la vista, la persona dijo que sí
        return j, *j.begin(name, args, root=str(getattr(loop.ctx.workspace, "root", "") or ""))
    try:
        j, action, h = await asyncio.to_thread(note)
    except EffectUncertain:
        raise ToolError(f"«{name}»: " + DOUBT[UNKNOWN] + ". No se repite sola: pregunta al usuario.") from None
    except (sqlite3.Error, OSError) as exc:
        raise ToolError(f"«{name}»: " + NOT_NOTED.format(why=exc)) from exc
    return j, h, "" if action == "execute" else ALREADY.format(name=name, key=h["idem_key"][:12])


# ── tarjeta «Reanudar» ───────────────────────────────────────────────────────
def offer(data_dir: Path, conv: str, run_id: str, prompt: str) -> None:
    """El mensaje con el que se retoma `run_id` enlaza con su cadena aunque no haya pasos guardados."""
    if (repo := _existing(data_dir)) is not None:
        _link(repo, _message_key(conv, prompt), _chain(repo, f"run:{run_id}") or run_id, conv)


def review(data_dir: Path, runs: list[dict]) -> list[dict]:
    """Corrige las ejecuciones interrumpidas (agent/resume.py) con lo que consta en el diario y lo que se ve en el disco. No ejecuta ni cambia
    nada. El registro de eventos se escribe en cola y puede perder lo último: manda el diario."""
    if not runs or (repo := _existing(data_dir)) is None:
        return runs
    for run in runs:
        rid = run["run_id"]
        with repo._lock:
            rows = [_row(r) for r in repo._db.execute(_ROW + "WHERE run_id=? OR (chain=? AND state IN ('intent','unknown')) ORDER BY rowid",
                                                      (rid, _chain(repo, f"run:{rid}") or rid))]
        if not rows:
            continue
        noted = {r["name"] for r in rows}
        run["pending"] = [c for c in run["pending"] if c["replay"] == "safe" or c["name"] not in noted]
        extra: dict[str, list[dict]] = {}
        for r in rows:
            call = {"call_id": r["key"], "name": r["name"], "target": r["target"] or None, "replay": "unsafe", "finished": True, "ok": True}
            if r["state"] == "confirmed":
                extra.setdefault(r["name"], []).append({**call, "state": "confirmed"})
            elif r["state"] in ("intent", "unknown"):
                got = outcome(r)
                if got == file_evidence.DONE:
                    run["completed"].append({**call, "state": "confirmed", "checked": got})
                else:
                    run["pending"].append({**call, "finished": False, "ok": None, "state": "unknown", "checked": got,
                                           "changed": changed_since(r["root"], r["ts"]) if got == UNKNOWN else []})
        for name, calls in extra.items():
            known = sum(1 for c in run["completed"] if c["name"] == name and c.get("ok") is not False and "checked" not in c)
            run["completed"] += calls[known:]
        run["blocked"] = [c for c in run["pending"] if c["replay"] == "unsafe" and c.get("checked") != file_evidence.NOT_STARTED]
    return runs
