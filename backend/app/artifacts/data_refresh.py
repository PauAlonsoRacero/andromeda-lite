"""data_refresh.py — ART2-031: actualización de un panel de datos FUERA del bucle de eventos, cancelable y con progreso por widget.

La ruta ejecuta `run()` en un hilo (`asyncio.to_thread`): los widgets (hasta 12 × 10 s) ya no congelan la API local. Hay a lo sumo un
trabajo por artefacto; `cancel()` lo detiene entre widgets (el que está en curso termina o vence por su propio plazo de 10 s) y NO
escribe resultado parcial. El resultado se guarda con `ArtifactStore.save_data_cache` (bajo el bloqueo del artefacto, atómico)."""
from __future__ import annotations

import threading
import time
import uuid
from pathlib import Path

from app.artifacts.kinds import data as _data

_JOBS: dict[str, "Job"] = {}
_G = threading.Lock()
KEEP_FINISHED_S = 300.0


class Busy(RuntimeError):
    pass


class Job:
    def __init__(self, aid: str, widgets: list[dict]):
        self.id = uuid.uuid4().hex[:8]
        self.aid = aid
        self.cancel_event = threading.Event()
        self.state = "running"                       # running | done | cancelled | error
        self.widgets = [{"id": w["id"], "state": "pending"} for w in widgets]
        self.started = time.time()
        self.finished: float | None = None
        self.error = ""

    def snapshot(self) -> dict:
        done = sum(1 for w in self.widgets if w["state"] in ("ok", "error"))
        return {"job": self.id, "id": self.aid, "state": self.state, "total": len(self.widgets), "done": done, "widgets": [dict(w) for w in self.widgets],
                "error": self.error, "elapsed": round((self.finished or time.time()) - self.started, 2)}


def begin(aid: str, content: dict) -> Job:
    with _G:
        now = time.time()
        for k, j in list(_JOBS.items()):                     # limpia lo viejo
            if j.finished and now - j.finished > KEEP_FINISHED_S:
                del _JOBS[k]
        cur = _JOBS.get(aid)
        if cur is not None and cur.state == "running":
            raise Busy("este panel ya se está actualizando")
        job = _JOBS[aid] = Job(aid, content["widgets"])
        return job


def status(aid: str) -> dict:
    with _G:
        j = _JOBS.get(aid)
        return j.snapshot() if j else {"job": None, "id": aid, "state": "idle", "total": 0, "done": 0, "widgets": []}


def cancel(aid: str) -> bool:
    with _G:
        j = _JOBS.get(aid)
        if j is None or j.state != "running":
            return False
        j.cancel_event.set()
        return True


def run(job: Job, store, art: dict, root: Path, mcp_query=None) -> dict:
    """Bloqueante: pensado para `asyncio.to_thread`. Lanza `RefreshCancelled` si se canceló (sin escribir nada)."""
    def on_progress(wid: str, state: str) -> None:
        for w in job.widgets:
            if w["id"] == wid:
                w["state"] = state

    try:
        res = _data.refresh(art["content"], root, cancel=job.cancel_event, on_progress=on_progress, mcp_query=mcp_query)
        res["revision"] = art["revision"]
        if job.cancel_event.is_set():
            raise _data.RefreshCancelled("actualización cancelada")
        store.save_data_cache(art["id"], res)
        job.state = "done"
        return res
    except _data.RefreshCancelled:
        job.state = "cancelled"
        raise
    except BaseException as exc:
        job.state, job.error = "error", str(exc)[:200]
        raise
    finally:
        job.finished = time.time()
