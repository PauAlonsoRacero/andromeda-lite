"""core/runs/transport.py — SSE y polling con el MISMO estado lógico (P58).

  · reduce(state, ev): estado de una ejecución a partir de sus eventos (texto público, fase, tareas, herramientas,
    aprobaciones, artefactos, uso, final/error). Idempotente: deduplica por (run_id, seq) y detecta huecos.
  · SSE: `to_sse(ev)` (id = run_id:seq) y `SSEDecoder` que acepta bytes en trozos arbitrarios (UTF-8 partido incluido).
  · Polling: `EventBuffer.since(cursor)` devuelve los eventos posteriores al cursor; si el cursor quedó fuera de la
    retención (hueco), devuelve un SNAPSHOT del estado + los eventos desde él (resincronización).
El cursor de eventos es independiente del offset de texto. Error y final se conservan hasta que el cliente confirma
(`ack`) o expiran (TTL documentado); un error se muestra aunque ya haya texto parcial.
"""
from __future__ import annotations

import codecs
import copy
import json
import re
import threading
import time

from app.core.runs.events import TERMINALES, RunEvent

MAX_EVENTS = 2000            # tope de cola por ejecución (los message.delta se compactan en el snapshot)
TTL_FINAL_S = 600            # un final/error no confirmado se conserva 10 minutos
# N41-015: límites en BYTES (MAX_EVENTS solo cuenta elementos). Un evento enorme se trunca (marca `truncated`), la cola
# retenida expulsa los más antiguos al estado base y el texto del estado/snapshot queda acotado.
MAX_EVENT_BYTES = 64 * 1024            # por evento serializado (UTF-8)
MAX_BUFFER_BYTES = 4 * 1024 * 1024     # cola retenida por ejecución
MAX_STATE_TEXT = 1_000_000             # caracteres de `text` en el estado/snapshot (el texto completo vive en el job)
MAX_SSE_EVENT_CHARS = 1_048_576        # SSEDecoder: evento o línea pendiente máximos


def empty_state(run_id: str = "") -> dict:
    return {"run_id": run_id, "last_seq": 0, "status": "pending", "phase": None, "text": "", "tasks": {}, "tools": {},
            "approvals": {}, "artifacts": {}, "usage": {}, "error": None, "final": None, "gaps": []}


def reduce(state: dict, ev: dict) -> dict:
    """Aplica un evento (dict de RunEvent). Duplicados → sin cambio; hueco → se anota (el cliente debe resincronizar)."""
    if ev["seq"] <= state["last_seq"]:
        return state                                  # duplicado (o ya incluido en un snapshot)
    if ev["seq"] != state["last_seq"] + 1:
        state["gaps"].append((state["last_seq"] + 1, ev["seq"] - 1))
    s, p, t = state, ev.get("payload") or {}, ev["type"]
    s["run_id"] = ev["run_id"]
    s["last_seq"] = ev["seq"]
    if t == "run.started":
        s["status"] = "running"
    elif t == "phase.changed":
        s["phase"] = p["phase"]
    elif t == "message.delta":
        libre = MAX_STATE_TEXT - len(s["text"])
        if len(p["text"]) <= libre:
            s["text"] += p["text"]
        else:                                            # N41-015: snapshot acotado; el texto íntegro lo da el offset del job
            s["text"] += p["text"][:max(0, libre)]
            s["text_truncated"] = True
    elif t == "task.updated":
        s["tasks"][p["task_id"]] = {**s["tasks"].get(p["task_id"], {}), **p}
    elif t in ("tool.started", "tool.finished"):
        s["tools"][p["call_id"]] = {**s["tools"].get(p["call_id"], {}), **p, "done": t == "tool.finished"}
    elif t == "approval.required":
        s["approvals"][p["approval_id"]] = p
        s["status"] = "waiting_approval"
    elif t == "artifact.ready":
        s["artifacts"][p["artifact_id"]] = p
    elif t == "usage.updated":
        s["usage"].update(p)
    elif t == "run.completed":
        s["status"], s["final"] = "completed", p
    elif t == "run.failed":
        s["status"], s["error"] = "failed", p
    elif t == "run.cancelled":
        s["status"], s["final"] = "cancelled", p
    return s


def replay(events: list[dict], state: dict | None = None) -> dict:
    s = copy.deepcopy(state) if state else empty_state()
    for e in sorted(events, key=lambda x: x["seq"]):
        s = reduce(s, e)
    return s


# ── SSE ──────────────────────────────────────────────────────────────────────────────────────────
def to_sse(ev: RunEvent | dict) -> bytes:
    d = ev.as_dict() if isinstance(ev, RunEvent) else ev
    return f"id: {d['run_id']}:{d['seq']}\nevent: run\ndata: {json.dumps(d, ensure_ascii=False)}\n\n".encode("utf-8")


_SALTO = re.compile(r"\r\n|\r|\n")


class SSEDecoder:
    """Bytes en trozos arbitrarios → eventos (dict). Parser INCREMENTAL (N41-012): tolera UTF-8 partido, LF/CR/CRLF
    (incluido CRLF partido entre trozos: un CR final se recuerda y su LF se descarta), comentarios y varios `data:`.
    Evento o línea pendiente > `max_event_chars` → ValueError (el decodificador debe descartarse). `finish()` vacía el
    decodificador y la última línea al llegar EOF."""

    def __init__(self, max_event_chars: int = MAX_SSE_EVENT_CHARS):
        self._dec = codecs.getincrementaldecoder("utf-8")()
        self._buf = ""
        self._datos: list[str] = []
        self._tam = 0
        self._skip_lf = False
        self._max = max_event_chars

    def _reset(self) -> None:
        self._buf, self._datos, self._tam, self._skip_lf = "", [], 0, False

    def _despachar(self, out: list[dict]) -> None:
        if not self._datos:
            return
        crudo, self._datos, self._tam = "\n".join(self._datos), [], 0
        try:
            out.append(json.loads(crudo))
        except ValueError:
            pass

    def _linea(self, ln: str, out: list[dict]) -> None:
        if ln == "":
            self._despachar(out)
            return
        if ln.startswith(":"):
            return
        campo, _, valor = ln.partition(":")
        if campo != "data":
            return
        if valor.startswith(" "):
            valor = valor[1:]
        self._tam += len(valor) + 1
        if self._tam > self._max:
            self._reset()
            raise ValueError("evento SSE demasiado grande")
        self._datos.append(valor)

    def _escanear(self, out: list[dict]) -> None:
        buf = self._buf
        if self._skip_lf and buf:
            if buf[0] == "\n":
                buf = buf[1:]
            self._skip_lf = False
        inicio = 0
        for m in _SALTO.finditer(buf):
            self._linea(buf[inicio:m.start()], out)
            if m.group() == "\r" and m.end() == len(buf):
                self._skip_lf = True                      # puede venir el LF en el trozo siguiente
            inicio = m.end()
        self._buf = buf[inicio:]
        if len(self._buf) > self._max:
            self._reset()
            raise ValueError("línea SSE demasiado grande")

    def feed(self, chunk: bytes) -> list[dict]:
        out: list[dict] = []
        self._buf += self._dec.decode(chunk)
        self._escanear(out)
        return out

    def finish(self) -> list[dict]:
        """EOF: procesa lo pendiente (última línea sin salto y evento sin línea en blanco)."""
        out: list[dict] = []
        try:
            self._buf += self._dec.decode(b"", final=True)
        except UnicodeDecodeError:
            pass                                          # secuencia UTF-8 truncada al final: se descarta
        if self._buf:
            self._linea(self._buf, out)
        self._despachar(out)
        self._reset()
        return out


# ── polling ──────────────────────────────────────────────────────────────────────────────────────
def _tam(d: dict) -> int:
    return len(json.dumps(d, ensure_ascii=False, default=str).encode("utf-8"))


def _acotar(d: dict, max_bytes: int) -> tuple[dict, int]:
    """Evento > max_bytes → copia con las cadenas recortadas y `truncated: True` (nunca crece sin tope)."""
    n = _tam(d)
    if n <= max_bytes:
        return d, n
    lim = max(16, max_bytes // 8)                         # ≥1 byte/car., hasta 4 por car. UTF-8 y varias claves
    payload = {k: (v if isinstance(v, (int, float, bool)) or v is None else str(v)[:lim])
               for k, v in (d.get("payload") or {}).items()}
    nuevo = {**d, "payload": payload, "truncated": True}
    n = _tam(nuevo)
    if n > max_bytes:
        nuevo["payload"] = {}
        n = _tam(nuevo)
    return nuevo, n


class EventBuffer:
    """Eventos de una ejecución en memoria con retención limitada; polling por cursor (seq)."""

    def __init__(self, run_id: str, max_events: int = MAX_EVENTS, clock=time.time,
                 max_bytes: int = MAX_BUFFER_BYTES, max_event_bytes: int = MAX_EVENT_BYTES):
        self.run_id, self.max_events, self.clock = run_id, max_events, clock
        self.max_bytes, self.max_event_bytes = max_bytes, max_event_bytes
        self.events: list[dict] = []
        self._sizes: list[int] = []
        self._bytes = 0
        self.base = empty_state(run_id)                # estado de lo ya expulsado de la cola
        self.acked = False
        self.finished_at: float | None = None
        self._lock = threading.Lock()

    def push(self, ev: RunEvent | dict) -> None:
        d = ev.as_dict() if isinstance(ev, RunEvent) else ev
        with self._lock:
            if self.events and d["seq"] <= self.events[-1]["seq"]:
                return                                  # duplicado
            d, tam = _acotar(d, self.max_event_bytes)
            self.events.append(d)
            self._sizes.append(tam)
            self._bytes += tam
            if d["type"] in TERMINALES:
                self.finished_at = self.clock()
            while len(self.events) > self.max_events or (self._bytes > self.max_bytes and len(self.events) > 1):
                self.base = reduce(self.base, self.events.pop(0))
                self._bytes -= self._sizes.pop(0)

    def since(self, cursor: int = 0) -> dict:
        with self._lock:
            primero = self.events[0]["seq"] if self.events else self.base["last_seq"] + 1
            if cursor < self.base["last_seq"]:          # el cursor cayó fuera de la retención: snapshot + resto
                return {"snapshot": copy.deepcopy(self.base), "events": list(self.events),
                        "cursor": self.events[-1]["seq"] if self.events else self.base["last_seq"]}
            nuevos = [e for e in self.events if e["seq"] > cursor]
            fin = nuevos[-1]["seq"] if nuevos else max(cursor, primero - 1)
            return {"snapshot": None, "events": nuevos, "cursor": fin}

    def state(self) -> dict:
        with self._lock:
            return replay(self.events, self.base)

    def ack(self) -> None:
        self.acked = True

    def expired(self) -> bool:
        return self.acked or (self.finished_at is not None and self.clock() - self.finished_at > TTL_FINAL_S)


def poll_client(buffer: EventBuffer, state: dict | None = None, cursor: int = 0) -> tuple[dict, int]:
    """Lo que hace la interfaz al consultar: aplica snapshot (si lo hay) y eventos; devuelve (estado, cursor)."""
    r = buffer.since(cursor)
    s = copy.deepcopy(r["snapshot"]) if r["snapshot"] is not None else (state or empty_state(buffer.run_id))
    for e in r["events"]:
        s = reduce(s, e)
    return s, r["cursor"]
