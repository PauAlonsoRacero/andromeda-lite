"""core/runs/mailbox.py — redirección de ejecución y cola de mensajes (P76).

Semánticas SEPARADAS (campo `kind`):
  add_context   añade información; se inyecta como mensaje del usuario en el siguiente punto seguro. NO concede permisos.
  change_goal   cambia el objetivo: se inyecta y además INVALIDA toda aprobación pendiente (la acción aprobada ya no es la misma).
  pause / resume   el bucle espera en el siguiente punto seguro hasta `resume`.
  cancel        parada; los efectos ya realizados se informan y no se revierten.
  enqueue_task  siguiente tarea cuando termine la actual (cola FIFO, inspeccionable y editable).
Puntos seguros: al inicio de cada ronda del bucle (nunca a mitad de una herramienta; una herramienta activa no cancelable
termina y SOLO ENTONCES se aplica el cambio, y así se registra). Cada mensaje lleva `run_id`: un mensaje de otra
ejecución se rechaza; cada aplicación produce una `revision` creciente y un evento `phase.changed` con detalle para que el
usuario sepa CUÁNDO se aplicó. Persistencia atómica por run (`mailbox-<run>.json`); al reiniciar, los mensajes no aplicados
siguen en cola y los ids evitan duplicados.
"""
from __future__ import annotations

import json
import os
import secrets
import threading
import time
from pathlib import Path

KINDS = ("add_context", "change_goal", "pause", "resume", "cancel", "enqueue_task")
MAX_TEXT = 8_000


class MailboxError(ValueError):
    pass


class Mailbox:
    def __init__(self, run_id: str, path: str | Path | None = None, *, clock=time.time, emit=None):
        self.run_id, self.path, self.clock = run_id, Path(path) if path else None, clock
        self.emit = emit or (lambda *a, **k: None)
        self._lock = threading.Lock()
        self.queue: list[dict] = []
        self.applied: list[dict] = []
        self.revision = 0
        self.paused = False
        self.cancelled = False
        self._ids: set[str] = set()
        if self.path and self.path.exists():
            try:
                d = json.loads(self.path.read_text(encoding="utf-8"))
                if d.get("run_id") == run_id:
                    self.queue, self.applied = d.get("queue", []), d.get("applied", [])
                    self.revision, self.paused = int(d.get("revision", 0)), bool(d.get("paused"))
                    self._ids = {m["id"] for m in self.queue + self.applied}
            except (OSError, ValueError):
                pass

    def _save(self) -> None:
        if not self.path:
            return
        from app.platform_support.fsutil import atomic_write_json  # CORE-04
        atomic_write_json(self.path, {"run_id": self.run_id, "queue": self.queue, "applied": self.applied,
                                      "revision": self.revision, "paused": self.paused}, ensure_ascii=False)

    # ── entrada ─────────────────────────────────────────────────────────────────────────────
    def post(self, kind: str, text: str = "", *, run_id: str | None = None, msg_id: str | None = None) -> dict:
        if kind not in KINDS:
            raise MailboxError(f"tipo desconocido: {kind}")
        if run_id is not None and run_id != self.run_id:
            raise MailboxError("el mensaje es de otra ejecución")             # nunca se aplica a la equivocada
        mid = msg_id or secrets.token_hex(6)
        with self._lock:
            if mid in self._ids:
                return next(m for m in self.queue + self.applied if m["id"] == mid)   # duplicado tras reinicio
            m = {"id": mid, "kind": kind, "text": str(text or "")[:MAX_TEXT], "ts": self.clock(), "status": "queued"}
            self._ids.add(mid)
            if kind == "cancel":
                self.cancelled = True
            self.queue.append(m)
            self._save()
        return dict(m)

    def pending(self) -> list[dict]:
        with self._lock:
            return [dict(m) for m in self.queue]

    def remove(self, msg_id: str) -> bool:
        with self._lock:
            antes = len(self.queue)
            self.queue = [m for m in self.queue if m["id"] != msg_id or m["kind"] == "cancel"]
            self._save()
            return len(self.queue) < antes

    # ── punto seguro ────────────────────────────────────────────────────────────────────────
    def drain(self, *, invalidate_approvals=None, blocked_by: str | None = None) -> dict:
        """Aplica lo encolado en orden. Devuelve {messages:[texto a inyectar], cancel, paused, next_tasks, revision}.
        `blocked_by`: nombre de la herramienta que acaba de terminar y retrasó la aplicación (se registra)."""
        out = {"messages": [], "cancel": False, "next_tasks": [], "revision": self.revision, "paused": self.paused}
        with self._lock:
            if not self.queue:
                return out
            for m in self.queue:
                self.revision += 1
                m.update(status="applied", applied_ts=self.clock(), revision=self.revision,
                         **({"delayed_by": blocked_by} if blocked_by else {}))
                k = m["kind"]
                if k in ("add_context", "change_goal"):
                    pref = "[Contexto adicional del usuario]" if k == "add_context" else "[Nuevo objetivo del usuario]"
                    out["messages"].append(f"{pref} {m['text']}")
                    if k == "change_goal" and invalidate_approvals:
                        invalidate_approvals()
                elif k == "pause":
                    self.paused = True
                elif k == "resume":
                    self.paused = False
                elif k == "cancel":
                    out["cancel"] = True
                elif k == "enqueue_task":
                    out["next_tasks"].append(m["text"])
                self.emit("phase.changed", {"phase": "redirigido", "detail": f"{k} aplicado (rev {self.revision})"
                                            + (f" tras terminar {blocked_by}" if blocked_by else "")})
            self.applied += self.queue
            self.queue = []
            out["revision"], out["paused"] = self.revision, self.paused
            self._save()
        return out

    def confirmation(self) -> list[str]:
        """Texto para el usuario: qué se aplicó y cuándo."""
        return [f"rev {m.get('revision')}: {m['kind']} aplicado" + (f" (esperó a {m['delayed_by']})" if m.get("delayed_by") else "")
                for m in self.applied]
