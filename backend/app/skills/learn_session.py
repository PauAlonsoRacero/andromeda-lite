"""skills/learn_session.py — NEW-63: sesión VISIBLE de aprendizaje desde conversaciones pasadas.

La persona la inicia sobre conversaciones que elige (y consiente). La sesión avanza **paso a paso a petición de la interfaz**
(`step`): cada paso lee UNA conversación o, al final, busca patrones y genera propuestas. Así no hay trabajo en segundo plano:
parar (`stop`) deja la sesión sin nada en marcha, descarta lo leído y no aplica nada.
  · Muestra qué lee (título redactado), qué patrones encuentra y qué propuestas genera (registro `log`).
  · Corregir el rumbo (`steer`): excluir conversaciones (las que aún no se han leído ya no se abren; las leídas se olvidan) y
    fijar un foco (solo cuentan las ejecuciones cuya petición lo contiene).
  · Solo lee conversaciones autorizadas; nunca incógnito ni `learning: false` (`from_runs.readable`); todo se redacta.
  · Las propuestas van al ciclo de NEW-26 (`LearningStore.add_proposal`, estado «proposed»): la sesión no activa nada.
Las sesiones viven en memoria (se pierden al reiniciar; no guardan contenido en disco).
"""
from __future__ import annotations

import threading
import time
import uuid

from app.skills import from_runs

MAX_SESSIONS = 20
MAX_CONVS = 50
MAX_LOG = 300


class SessionManager:
    def __init__(self, now=time.time):
        self._s: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._now = now

    def _log(self, s: dict, kind: str, **kw) -> None:
        s["log"].append({"seq": len(s["log"]) + 1, "ts": self._now(), "kind": kind, **kw})
        del s["log"][:-MAX_LOG]

    def start(self, conversations: list[str], *, consent, focus: str = "") -> dict:
        if consent is not True:
            from app.skills.trial import LearnError
            raise LearnError("err.learn_consent")
        convs = list(dict.fromkeys(str(c)[:128] for c in conversations or [] if c))[:MAX_CONVS]
        with self._lock:
            for sid in sorted(self._s, key=lambda k: self._s[k]["created"])[:max(0, len(self._s) - MAX_SESSIONS + 1)]:
                self._s.pop(sid, None)
            sid = uuid.uuid4().hex[:12]
            s = {"id": sid, "state": "running", "created": self._now(), "queue": convs, "read": [], "skipped": [], "excluded": [],
                 "focus": " ".join(str(focus or "").split())[:80], "runs": [], "patterns": [], "proposals": [], "log": []}
            self._log(s, "start", total=len(convs))
            self._s[sid] = s
            return self.view(sid)

    def _get(self, sid: str) -> dict:
        s = self._s.get(sid)
        if not s:
            from app.skills.trial import LearnError
            raise LearnError("err.learn_not_found")
        return s

    def view(self, sid: str) -> dict:
        s = self._get(sid)
        return {k: v for k, v in s.items() if k != "runs"} | {"pending": len(s["queue"]), "runs_seen": len(s["runs"])}

    def steer(self, sid: str, *, exclude=(), focus: str | None = None) -> dict:
        from app.skills.trial import LearnError
        with self._lock:
            s = self._get(sid)
            if s["state"] != "running":
                raise LearnError("err.learn_state")
            ex = [str(c)[:128] for c in exclude or () if c]
            if ex:
                s["excluded"] = sorted(set(s["excluded"]) | set(ex))
                s["queue"] = [c for c in s["queue"] if c not in s["excluded"]]
                s["runs"] = [r for r in s["runs"] if r["conv"] not in s["excluded"]]
            if focus is not None:
                s["focus"] = " ".join(str(focus).split())[:80]
            self._log(s, "steer", excluded=ex, focus=s["focus"])
            return self.view(sid)

    def stop(self, sid: str) -> dict:
        with self._lock:
            s = self._get(sid)
            if s["state"] == "running":
                s["state"] = "stopped"
                s["queue"], s["runs"] = [], []
                self._log(s, "stop")
            return self.view(sid)

    def step(self, sid: str, *, chat_store, eventlog, store=None, known_tools: set[str] | None = None, current=None) -> dict:
        """Un paso visible. Fuera de `running` no hace nada (409 en la ruta)."""
        from app.skills.trial import LearnError
        with self._lock:
            s = self._get(sid)
            if s["state"] != "running":
                raise LearnError("err.learn_state")
            if s["queue"]:
                cid = s["queue"].pop(0)
                r = from_runs.read_conversation(cid, chat_store=chat_store, eventlog=eventlog)
                if r["skipped"]:
                    s["skipped"].append({"conv": cid, "reason": r["skipped"]})
                    self._log(s, "skipped", conv=cid, reason=r["skipped"])
                else:
                    s["read"].append(cid)
                    s["runs"] += r["runs"]
                    ok = [x for x in r["runs"] if not x.get("excluded")]
                    self._log(s, "reading", conv=cid, title=r["title"], runs=len(r["runs"]), usable=len(ok),
                              excluded=sorted({x["excluded"] for x in r["runs"] if x.get("excluded")}),
                              redacted=sum((r.get("redactions") or {}).values()))
                return self.view(sid)
            runs = s["runs"]
            if s["focus"]:
                f = s["focus"].lower()
                runs = [r for r in runs if f in (r.get("request") or "").lower()]
            props = from_runs.propose(runs, known_tools=known_tools, current=current)
            for p in props:
                s["patterns"].append({"pattern": p["pattern"], "support": p["support"]})
                self._log(s, "pattern", pattern=p["pattern"], support=p["support"], params=[x["name"] for x in p["params"]])
                if store is not None:
                    e = store.add_proposal(p, known_tools=known_tools, source="session")
                    s["proposals"].append(e["id"])
                    self._log(s, "proposal", id=e["id"], name=p["name"], passed=e["evaluation"]["passed"])
            if not props:
                self._log(s, "no_pattern")
            s["state"], s["runs"] = "done", []
            self._log(s, "done", proposals=len(s["proposals"]))
            return self.view(sid)
