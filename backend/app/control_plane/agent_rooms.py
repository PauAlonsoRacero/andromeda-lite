"""agent/mas_rooms.py — NEW-39: salas de agentes temporales, ensambladas desde una plantilla o una petición.

Una sala = objetivo + roles (perfil de subagente existente + encargo) + presupuesto compartido + criterio de cierre, montada SOBRE lo
que ya hay: `TeamRun` (presupuesto y candado únicos, un solo LLM en vuelo), `TaskRepository` (una tarea por rol, con lease y fencing),
`Mailbox` (NEW-17: los resultados se anuncian como mensajes correlacionados) y `ClaimRegistry` (NEW-33). No hay otro motor de agentes.

Ciclo: open → working → review → closed | rejected · stopped_budget · cancelled · failed.
  · El trabajo de cada rol termina en `produced`, NUNCA en verificado: que los agentes «estén de acuerdo» no verifica nada. El rol
    verificador (si lo hay) deja su dictamen como evidencia independiente, y el cierre exige SIEMPRE una persona (`review`).
  · Presupuesto: llamadas y tokens compartidos (los de `TeamRun`) y tiempo total. Al agotarse, la sala se detiene y cancela lo pendiente.
  · Cancelar la sala cancela su ejecución en curso, sus tareas (fence nuevo: un resultado tardío no cuela), sus mensajes y reclamos.
  · Se destruye al terminar: se cierra y borra su base temporal; queda solo la traza (`<datos>/rooms/<id>.json`), sin cuerpos de
    herramientas ni del modelo más allá del resumen de cada rol.
"""
from __future__ import annotations

import asyncio
import json
import time
import uuid
from pathlib import Path

from app.platform_support import paths as _paths

TERMINAL = ("closed", "rejected", "stopped_budget", "cancelled", "failed")
MAX_ROLES = 6
MAX_SECONDS = 1800.0
CLOSE_CRITERIA = ("human_review",)
TEMPLATES = {
    "research": {"goal_hint": "investigar una pregunta con evidencias", "roles": [
        {"name": "investigador", "profile": "explorador", "task": "Reúne evidencias sobre el objetivo y cítalas."},
        {"name": "verificador", "profile": "verificador", "task": "Comprueba de forma independiente lo que reunió el investigador."}],
        "budget": {"max_calls": 4, "max_tokens": 40_000, "max_seconds": 900}},
    "review": {"goal_hint": "revisar un cambio o documento", "roles": [
        {"name": "lector", "profile": "lector", "task": "Lee el material y resume riesgos y dudas."},
        {"name": "verificador", "profile": "verificador", "task": "Verifica cada riesgo señalado con evidencia."}],
        "budget": {"max_calls": 3, "max_tokens": 30_000, "max_seconds": 600}},
}


class RoomError(Exception):
    def __init__(self, key: str, msg: str = ""):
        self.key = key
        super().__init__(msg or key)


def rooms_dir() -> Path:
    return _paths.data_dir() / "rooms"


def _now() -> float:
    return time.time()


def build_spec(body: dict, profiles: set[str]) -> dict:
    """Valida una petición (plantilla o roles explícitos) y devuelve la especificación de la sala."""
    tpl = str(body.get("template") or "")
    if tpl and tpl not in TEMPLATES:
        raise RoomError("room_unknown_template")
    base = TEMPLATES.get(tpl, {})
    goal = str(body.get("goal") or "").strip()[:2000]
    if not goal:
        raise RoomError("room_goal_required")
    roles = body.get("roles") or base.get("roles") or []
    if not isinstance(roles, list) or not 1 <= len(roles) <= MAX_ROLES:
        raise RoomError("room_bad_roles")
    out_roles, seen = [], set()
    for r in roles:
        if not isinstance(r, dict):
            raise RoomError("room_bad_roles")
        name, prof = str(r.get("name") or r.get("profile") or "").strip()[:40], str(r.get("profile") or "")
        if not name or name in seen or name == "lead":
            raise RoomError("room_bad_roles")
        if prof not in profiles:
            raise RoomError("room_unknown_profile")
        seen.add(name)
        out_roles.append({"name": name, "profile": prof, "task": str(r.get("task") or "")[:1000]})
    b = {**base.get("budget", {}), **(body.get("budget") or {})}
    try:
        budget = {"max_calls": max(1, min(20, int(b.get("max_calls") or len(out_roles)))),
                  "max_tokens": max(1000, min(500_000, int(b.get("max_tokens") or 60_000))),
                  "max_seconds": max(5.0, min(MAX_SECONDS, float(b.get("max_seconds") or 900)))}
    except (TypeError, ValueError) as exc:
        raise RoomError("room_bad_budget") from exc
    close = str(body.get("close") or "human_review")
    if close not in CLOSE_CRITERIA:
        raise RoomError("room_bad_close")
    return {"template": tpl or None, "goal": goal, "roles": out_roles, "budget": budget, "close": close,
            "project_id": str(body.get("project_id") or "") or None}


class Room:
    """Una sala viva. `runner(profile, task, inputs) -> dict` ejecuta un rol (en producción: `TeamRun.child_runner`)."""

    def __init__(self, spec: dict, *, room_id: str | None = None, directory: Path | None = None) -> None:
        from app.agent.mas_claims import ClaimRegistry
        from app.harness.mas_team import TeamRun
        self.id = room_id or "room-" + uuid.uuid4().hex[:10]
        self.dir = Path(directory or rooms_dir())
        self.dir.mkdir(parents=True, exist_ok=True)
        self.spec = spec
        self.db = self.dir / f"{self.id}.db"
        b = spec["budget"]
        self.team = TeamRun(self.id, self.db, max_calls=b["max_calls"], max_tokens=b["max_tokens"])
        self.claims = ClaimRegistry(self.db)
        self.state = {"id": self.id, "status": "open", "goal": spec["goal"], "template": spec["template"], "roles": spec["roles"],
                      "budget": b, "close": spec["close"], "project_id": spec.get("project_id"), "created_at": _now(),
                      "results": {}, "trace": [], "usage": {"calls": 0, "tokens": 0, "seconds": 0.0}, "review": None,
                      "destroyed": False}
        self.task: asyncio.Task | None = None
        for r in spec["roles"]:
            self.team.tasks.add_task(f"{self.id}:{r['name']}", self.id, owned_resources=())
        self._trace("created", detail={"roles": [r["name"] for r in spec["roles"]]})

    # ── traza ───────────────────────────────────────────────────────────────
    def _trace(self, kind: str, role: str | None = None, detail=None) -> None:
        self.state["trace"].append({"ts": round(_now(), 3), "kind": kind, "role": role, "detail": detail})
        self.save()

    def save(self) -> None:
        from app.platform_support.fsutil import atomic_write_text as _awt  # CORE-04
        self.state["usage"].update({"calls": self.team.budget.used, "tokens": self.team.budget.tokens_used})
        _awt(self.dir / f"{self.id}.json", json.dumps(self.state, ensure_ascii=False, indent=1, default=str))

    def _status(self, st: str, **detail) -> None:
        self.state["status"] = st
        self._trace("status", detail={"status": st, **detail})

    # ── trabajo ─────────────────────────────────────────────────────────────
    async def work(self, runner) -> dict:
        from app.harness.subagents import SubagentError
        t0 = time.monotonic()
        self._status("working")
        try:
            await asyncio.wait_for(self._roles(runner, SubagentError), timeout=self.spec["budget"]["max_seconds"])
        except asyncio.TimeoutError:
            self._stop_budget("seconds")
        except asyncio.CancelledError:
            if self.state["status"] not in TERMINAL:
                self.cancel(reason="cancelled")
            raise
        except Exception as exc:                        # noqa: BLE001 — fallo de un rol: la sala falla con traza, sin seguir a ciegas
            if self.state["status"] not in TERMINAL:
                self.team.cancel()
                self._status("failed", error=type(exc).__name__)
                self.destroy()
        finally:
            self.state["usage"]["seconds"] = round(time.monotonic() - t0, 3)
            self.save()
        return self.state

    async def _roles(self, runner, SubagentError) -> None:
        for r in self.spec["roles"]:
            if self.state["status"] != "working":
                return
            tid = f"{self.id}:{r['name']}"
            c = self.team.tasks.claim(r["name"], run_id=self.id, ttl=self.spec["budget"]["max_seconds"])
            if c is None or c.task_id != tid:
                raise RuntimeError("orden de tareas inesperado")
            self.team.tasks.start(tid, r["name"], c.fence)
            self.team.mailbox.heartbeat(self.id, r["name"], ttl=self.spec["budget"]["max_seconds"])
            previos = {k: v.get("summary", "") for k, v in self.state["results"].items()}
            encargo = f"OBJETIVO DE LA SALA: {self.spec['goal']}\nTU PAPEL ({r['name']}): {r['task']}"
            self._trace("role_started", r["name"])
            try:
                res = await runner(r["profile"], encargo, {"previous_results": previos} if previos else None)
            except SubagentError as exc:
                if "cuota" in str(exc) or "presupuesto" in str(exc):
                    self._stop_budget("calls" if "cuota" in str(exc) else "tokens")
                    return
                raise
            if (res or {}).get("stop") == "cancelled":
                self.cancel(reason="cancelled")
                return
            summary = str((res or {}).get("summary") or "")[:4000]
            self.state["results"][r["name"]] = {"summary": summary, "citations": list((res or {}).get("citations") or [])[:20],
                                                "tokens": int((res or {}).get("tokens_used") or 0), "profile": r["profile"]}
            self.team.tasks.submit(tid, r["name"], c.fence, f"room:{self.id}:{r['name']}")
            _ib = self.team.mailbox.inbox(self.id, "lead")
            if _ib["mode"] is None and _ib["policy"] is None:                       # CC-34: los roles son subagentes de solo lectura (modo «plan»)
                self.team.mailbox.set_inbox(self.id, "lead", None, mode="ask")      # y quien recibe es el principal en el modo por defecto: se acepta
            self.team.mailbox.send(run_id=self.id, sender=r["name"], recipient="lead", body=summary, classification="result",
                                   task_id=tid, project_id=self.spec.get("project_id"), evidence_refs=[f"room:{self.id}:{r['name']}"],
                                   sender_mode="plan")
            self._trace("role_produced", r["name"], detail={"tokens": self.state["results"][r["name"]]["tokens"]})
        if self.state["status"] == "working":
            # Criterio de cierre: revisión humana. El acuerdo de los agentes no verifica ni aprueba nada.
            self._status("review")

    def _stop_budget(self, which: str) -> None:
        self.team.cancel()
        self._status("stopped_budget", exhausted=which)
        self.destroy()

    # ── control humano ──────────────────────────────────────────────────────
    def review(self, *, approved: bool, reviewer: str = "human", note: str = "") -> dict:
        if self.state["status"] != "review":
            raise RoomError("room_not_in_review")
        integrated = []
        if approved:
            for r in self.spec["roles"]:
                tid = f"{self.id}:{r['name']}"
                if self.team.tasks.get(tid)["status"] == "produced":
                    self.team.tasks.verify(tid, True, f"{reviewer}:ui")
                    if self.team.tasks.integrate(tid, self.team.tasks.get(tid)["fence"]):
                        integrated.append(r["name"])
        else:
            self.team.cancel()
        self.state["review"] = {"approved": bool(approved), "by": reviewer, "note": str(note)[:500], "at": _now(), "integrated": integrated}
        self._status("closed" if approved else "rejected")
        self.destroy()
        return self.state

    def cancel(self, *, reason: str = "cancelled") -> dict:
        if self.state["status"] in TERMINAL:
            return self.state
        if self.task is not None and not self.task.done() and self.task is not asyncio.current_task():
            self.task.cancel()
        out = self.team.cancel()
        self.claims.release_run(self.id)
        self._status("cancelled", tasks=len(out["tasks"]), messages=out["messages"], reason=reason)
        self.destroy()
        return self.state

    def tasks(self) -> list[dict]:
        if self.state["destroyed"]:
            return self.state.get("final_tasks", [])
        return [{"id": t["id"], "status": t["status"]} for t in self.team.tasks.by_run(self.id)]

    def destroy(self) -> None:
        """Al terminar: se guarda el estado final de las tareas en la traza y se borra la base temporal de la sala."""
        if self.state["destroyed"]:
            return
        self.state["final_tasks"] = [{"id": t["id"], "status": t["status"]} for t in self.team.tasks.by_run(self.id)]
        self.team.close()
        self.claims.close()
        for suf in ("", "-wal", "-shm", "-journal"):
            try:
                Path(str(self.db) + suf).unlink()
            except FileNotFoundError:
                pass
        self.state["destroyed"] = True
        self._trace("destroyed")


def load_trace(room_id: str, directory: Path | None = None) -> dict | None:
    if not room_id.replace("-", "").isalnum():
        return None
    p = Path(directory or rooms_dir()) / f"{room_id}.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def list_traces(directory: Path | None = None, limit: int = 50) -> list[dict]:
    d = Path(directory or rooms_dir())
    out = []
    for p in sorted(d.glob("room-*.json"), key=lambda x: x.stat().st_mtime, reverse=True)[:limit]:
        try:
            s = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        out.append({k: s.get(k) for k in ("id", "status", "goal", "template", "created_at", "usage", "destroyed")})
    return out
