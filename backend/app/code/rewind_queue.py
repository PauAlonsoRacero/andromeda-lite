"""rewind_queue.py — cola de rehacer de «volver a este punto» (CODE-07), persistente.

Al volver a un punto en la conversación, los mensajes retirados (la «cola») y el punto previo del código (`pre_cp`) se podían rehacer solo mientras
la ventana no se recargara: vivían en memoria del navegador. Aquí se guardan en `<datos>/rewind_queue.json` (escritura atómica con permisos 0600,
`atomic_write_json`) para que sobrevivan a recargar la interfaz y a reiniciar la app o el servidor.

Reglas:
  · Incógnito = SOLO MEMORIA: lo guardado con `incognito=True` nunca toca el disco (se pierde al cerrar el proceso).
  · Caduca: 7 días desde que se guarda (`TTL_S`); lo caducado no se devuelve y se purga al escribir.
  · Topes: como mucho `MAX_QUEUES` conversaciones (se expulsa la más antigua) y `MAX_BYTES` por cola; una cola mayor NO se guarda
    (`persisted: False`, la interfaz la conserva en memoria como antes).
  · Una cola por conversación: rehacer o volver a otro punto la sustituye.
  · Sin texto de mensajes en los registros: solo identificadores recortados y recuentos.
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from app.platform_support.fsutil import atomic_write_json, locked

log = logging.getLogger("andromeda.rewind_queue")

TTL_S = 7 * 24 * 3600
MAX_QUEUES = 10
MAX_BYTES = 2 * 1024 * 1024
MAX_MESSAGES = 500
FILE_NAME = "rewind_queue.json"
_VERSION = 1


class QueueError(ValueError):
    """Entrada no válida (la ruta la convierte en 400)."""


def _tag(conv: str) -> str:
    """Identificador corto y no reversible para los registros (nunca el id real ni texto del usuario)."""
    return hashlib.sha256(conv.encode("utf-8", "replace")).hexdigest()[:8]


def validate(conv: str, rec: Any) -> dict:
    """Normaliza y valida lo que manda la interfaz. Devuelve el registro limpio (sin tiempos) o lanza QueueError."""
    if not isinstance(conv, str) or not conv or len(conv) > 200 or "\0" in conv:
        raise QueueError("conversación no válida")
    if not isinstance(rec, dict):
        raise QueueError("se esperaba un objeto")
    cp, pre = rec.get("cp"), rec.get("pre_cp")
    if not isinstance(cp, int) or isinstance(cp, bool) or cp < 0:
        raise QueueError("cp debe ser un entero ≥ 0")
    if pre is not None and (not isinstance(pre, int) or isinstance(pre, bool) or pre < 0):
        raise QueueError("pre_cp debe ser un entero ≥ 0 o null")
    fid = rec.get("fid")
    if fid is not None and (not isinstance(fid, str) or not fid or len(fid) > 64):
        raise QueueError("fid no válido")
    msgs = rec.get("messages", [])
    if not isinstance(msgs, list) or len(msgs) > MAX_MESSAGES or not all(isinstance(m, dict) for m in msgs):
        raise QueueError(f"messages debe ser una lista de hasta {MAX_MESSAGES} objetos")
    anchor = rec.get("anchor") or {"count": 0, "last_id": None}
    if (not isinstance(anchor, dict) or not isinstance(anchor.get("count"), int) or isinstance(anchor.get("count"), bool) or anchor["count"] < 0
            or (anchor.get("last_id") is not None and (not isinstance(anchor["last_id"], str) or len(anchor["last_id"]) > 200))):
        raise QueueError("anchor debe ser {count, last_id}")
    chat = bool(rec.get("chat", bool(msgs)))
    if chat and not msgs:
        raise QueueError("chat sin mensajes")
    return {"cp": cp, "pre_cp": pre, "fid": fid, "chat": chat, "messages": msgs,
            "anchor": {"count": anchor["count"], "last_id": anchor.get("last_id")}}


class RewindQueueStore:
    def __init__(self, data_dir: Path, now: Callable[[], float] = time.time):
        self.path = Path(data_dir) / FILE_NAME
        self._now = now
        self._mem: dict[str, dict] = {}          # incógnito: nunca se escribe
        self._guard = threading.RLock()

    # ── disco ───────────────────────────────────────────────────────────────
    def _read(self) -> dict[str, dict]:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            log.warning("cola de rehacer ilegible (%s): se empieza vacía", type(exc).__name__)   # sin contenido del archivo
            return {}
        q = d.get("queues") if isinstance(d, dict) and d.get("version") == _VERSION else None
        return {k: v for k, v in q.items() if isinstance(k, str) and isinstance(v, dict)} if isinstance(q, dict) else {}

    def _write(self, queues: dict[str, dict]) -> None:
        if not queues:
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass
            return
        atomic_write_json(self.path, {"version": _VERSION, "queues": queues}, ensure_ascii=False)

    def _live(self, queues: dict[str, dict]) -> dict[str, dict]:
        t = self._now()
        return {k: v for k, v in queues.items() if isinstance(v.get("expires_at"), (int, float)) and v["expires_at"] > t}

    # ── API ─────────────────────────────────────────────────────────────────
    def put(self, conv: str, rec: Any, incognito: bool = False) -> dict:
        """Guarda (o sustituye) la cola de `conv`. Devuelve {persisted, reason?, expires_at}. Incógnito: solo memoria."""
        r = validate(conv, rec)
        size = len(json.dumps(r["messages"], ensure_ascii=False).encode("utf-8"))
        t = self._now()
        full = {**r, "saved_at": t, "expires_at": t + TTL_S}
        with self._guard, locked(self.path):
            self._mem.pop(conv, None)
            original = self._read()
            queues = self._live(original)
            queues.pop(conv, None)                    # la cola anterior de esta conversación queda sustituida (o retirada)
            if incognito:
                self._mem[conv] = full
                if queues != original:                # solo se reescribe el disco si cambió OTRA cosa (p. ej. se purgó lo caducado o se retiró una cola antigua)
                    self._write(queues)
                return {"persisted": False, "reason": "incognito", "expires_at": full["expires_at"]}
            if size > MAX_BYTES:
                if queues != original:
                    self._write(queues)
                log.info("cola de rehacer demasiado grande (%d mensajes) para %s: solo en memoria de la interfaz", len(r["messages"]), _tag(conv))
                return {"persisted": False, "reason": "too_large", "expires_at": full["expires_at"]}
            queues[conv] = full
            while len(queues) > MAX_QUEUES:
                queues.pop(min(queues, key=lambda k: queues[k].get("saved_at", 0)))
            self._write(queues)
            log.info("cola de rehacer guardada para %s: %d mensaje(s)", _tag(conv), len(r["messages"]))
            return {"persisted": True, "reason": None, "expires_at": full["expires_at"]}

    def get(self, conv: str) -> dict | None:
        """La cola vigente de `conv` (memoria de incógnito primero, luego disco) o None si no hay o caducó."""
        if not isinstance(conv, str) or not conv or len(conv) > 200:
            return None
        with self._guard:
            m = self._mem.get(conv)
            if m is not None:
                if m["expires_at"] > self._now():
                    return m
                self._mem.pop(conv, None)
            v = self._read().get(conv)
        return v if v and v.get("expires_at", 0) > self._now() else None

    def delete(self, conv: str) -> bool:
        with self._guard, locked(self.path):
            hubo = self._mem.pop(conv, None) is not None
            queues = self._read()
            if conv in queues:
                hubo = True
                queues.pop(conv)
            self._write(self._live(queues))
            return hubo

    def purge(self) -> int:
        """Quita lo caducado del disco y de la memoria. Devuelve cuántas colas quitó."""
        with self._guard, locked(self.path):
            antes = self._read()
            vivas = self._live(antes)
            if len(vivas) != len(antes):
                self._write(vivas)
            t = self._now()
            for k in [k for k, v in self._mem.items() if v["expires_at"] <= t]:
                self._mem.pop(k)
            return len(antes) - len(vivas)
