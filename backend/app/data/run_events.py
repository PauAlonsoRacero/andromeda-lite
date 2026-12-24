"""core/runs/events.py — RunEvent v1 (P57 + enmienda §11: actividad, plan, mensaje público, artefacto y entrega separados).

Un evento: schema_version, run_id, project_id, seq (monótono por ejecución, desde 1), timestamp, type y payload validado.
Tipos: run.started · phase.changed · task.updated · tool.started · tool.finished · approval.required · artifact.ready ·
usage.updated · message.delta (mensaje público) · run.completed · run.failed · run.cancelled.
Reglas: se rechaza un evento inválido; un estado terminal no vuelve a «running»; los secretos se redactan y el
razonamiento privado (thinking/reasoning) NUNCA se emite. Los errores son tipados (`code` de una lista cerrada).
"""
from __future__ import annotations

import re
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field

SCHEMA_VERSION = 1
TERMINALES = {"run.completed", "run.failed", "run.cancelled"}
ERROR_CODES = {"model_unavailable", "context_overflow", "tool_error", "permission_denied", "timeout", "cancelled",
               "network", "internal", "interrupted"}
# tipo → (campos obligatorios, campos permitidos)
TIPOS: dict[str, tuple[set[str], set[str]]] = {
    "run.started": ({"kind"}, {"kind", "model", "level", "title"}),
    "phase.changed": ({"phase"}, {"phase", "detail"}),
    "task.updated": ({"task_id", "status"}, {"task_id", "status", "title", "revision", "attempt"}),
    "tool.started": ({"call_id", "tool"}, {"call_id", "tool", "args_preview", "attempt"}),
    "tool.finished": ({"call_id", "tool", "ok"}, {"call_id", "tool", "ok", "ms", "error_code", "result_preview"}),
    "approval.required": ({"approval_id", "action"}, {"approval_id", "action", "hash", "risk"}),
    "artifact.ready": ({"artifact_id", "kind"}, {"artifact_id", "kind", "path", "title", "revision"}),
    "usage.updated": (set(), {"prompt_tokens", "completion_tokens", "num_ctx", "saturation"}),
    "message.delta": ({"text"}, {"text"}),
    "run.completed": (set(), {"final_text_len", "outputs"}),
    "run.failed": ({"code"}, {"code", "message", "retryable"}),
    "run.cancelled": (set(), {"by", "effects"}),
}
PRIVADO = {"thinking", "reasoning", "chain_of_thought", "scratchpad"}
_SECRETO = re.compile(r"(sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|"
                      r"-----BEGIN [A-Z ]*PRIVATE KEY-----|(?i:(api[_-]?key|token|password|secret)\s*[=:]\s*)\S{6,})")
MAX_TEXT = 20_000


class InvalidEvent(ValueError):
    pass


def redact(v):
    if isinstance(v, str):
        from app.security.credentials import scrub                    # P71: valores de credenciales ya resueltos
        return scrub(_SECRETO.sub("[REDACTADO]", v))[:MAX_TEXT]
    if isinstance(v, dict):
        return {k: redact(x) for k, x in v.items() if k not in PRIVADO}
    if isinstance(v, list):
        return [redact(x) for x in v[:200]]
    return v


@dataclass(frozen=True)
class RunEvent:
    run_id: str
    seq: int
    type: str
    payload: dict = field(default_factory=dict)
    project_id: str | None = None
    timestamp: float = field(default_factory=time.time)
    schema_version: int = SCHEMA_VERSION
    event_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])

    def as_dict(self) -> dict:
        return asdict(self)


def validate(ev: RunEvent) -> None:
    if ev.schema_version != SCHEMA_VERSION:
        raise InvalidEvent(f"schema_version {ev.schema_version} no soportada")
    if ev.type not in TIPOS:
        raise InvalidEvent(f"tipo desconocido: {ev.type}")
    if not ev.run_id or not isinstance(ev.seq, int) or ev.seq < 1:
        raise InvalidEvent("run_id y seq ≥ 1 obligatorios")
    oblig, perm = TIPOS[ev.type]
    claves = set(ev.payload)
    if oblig - claves:
        raise InvalidEvent(f"{ev.type}: faltan {sorted(oblig - claves)}")
    if claves - perm:
        raise InvalidEvent(f"{ev.type}: campos no permitidos {sorted(claves - perm)}")
    if ev.type == "run.failed" and ev.payload["code"] not in ERROR_CODES:
        raise InvalidEvent(f"código de error no tipado: {ev.payload['code']}")
    if ev.type == "tool.finished" and ev.payload.get("error_code") not in (None, *ERROR_CODES):
        raise InvalidEvent("error_code no tipado")


class RunEmitter:
    """Emite eventos de UNA ejecución: seq monótono, validación, redacción y guarda de estado terminal."""

    def __init__(self, run_id: str | None = None, project_id: str | None = None, sinks: list | None = None):
        self.run_id = run_id or uuid.uuid4().hex
        self.project_id = project_id
        self.seq = 0
        self.terminal: str | None = None
        self.events: list[RunEvent] = []
        self.sinks = list(sinks or [])
        self._lock = threading.Lock()

    def emit(self, type_: str, **payload) -> RunEvent:
        with self._lock:
            if self.terminal is not None:
                raise InvalidEvent(f"la ejecución ya terminó ({self.terminal}): no vuelve a running")
            if type_ == "run.started" and self.seq:
                raise InvalidEvent("run.started solo puede ser el primer evento")
            if self.seq == 0 and type_ != "run.started":
                raise InvalidEvent("el primer evento debe ser run.started")
            ev = RunEvent(self.run_id, self.seq + 1, type_, redact(payload), self.project_id)
            validate(ev)
            self.seq += 1
            if type_ in TERMINALES:
                self.terminal = type_
            self.events.append(ev)
        for s in self.sinks:
            try:
                s(ev)
            except Exception:                         # noqa: BLE001 — un sumidero roto no corta la ejecución
                pass
        return ev
