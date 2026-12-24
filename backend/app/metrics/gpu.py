"""
gpu.py — Muestras de GPU NVIDIA (VRAM, temperatura, potencia, uso) para el panel de hardware de MLOps (1.3, fase 3).

Solo NVIDIA vía `nvidia-smi` (ya lo usa el detector de hardware). Sin GPU NVIDIA → no hay muestra, y la interfaz lo dice.
Se muestrea SOLO cuando la pantalla de métricas lo pide (no hay sondeo permanente en segundo plano) y cada muestra mide cuánto
tardó `nvidia-smi` (`sample_ms`): así el coste de refresco queda a la vista en vez de suponerse. El historial dura 7 días.
NO verificado con una GPU real en este entorno (solo con un nvidia-smi falso).
"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path

from app.core.db import open_db

QUERY = "index,name,memory.used,memory.total,temperature.gpu,power.draw,utilization.gpu"
RETENTION_S = 7 * 86400
MIN_GAP_S = 2.0      # nunca más de una muestra cada 2 s, aunque varias pestañas lo pidan


def _num(s: str) -> float | None:
    s = s.strip()
    if not s or s.startswith("[") or s.lower() in ("n/a", "not supported"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def parse(output: str) -> list[dict]:
    """Salida CSV de nvidia-smi → una entrada por GPU. Campos no disponibles = None (no 0)."""
    gpus = []
    for line in output.strip().splitlines():
        p = [x.strip() for x in line.split(",")]
        if len(p) < 7:
            continue
        gpus.append({"index": int(_num(p[0]) or 0), "name": p[1], "mem_used_mb": _num(p[2]), "mem_total_mb": _num(p[3]),
                     "temp_c": _num(p[4]), "power_w": _num(p[5]), "util_pct": _num(p[6])})
    return gpus


def sample(run=None) -> dict | None:
    """Una muestra ahora mismo, o None si no hay nvidia-smi / falla. `run` inyectable para pruebas."""
    if run is None:
        from app.platform_support.subprocess import silent_run as run
    t0 = time.perf_counter()
    try:
        r = run(["nvidia-smi", f"--query-gpu={QUERY}", "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=3)
    except Exception:                                   # noqa: BLE001 — sin nvidia-smi es lo normal en muchos equipos
        return None
    ms = (time.perf_counter() - t0) * 1000.0
    if getattr(r, "returncode", 1) != 0:
        return None
    gpus = parse(r.stdout or "")
    return {"ts": time.time(), "gpus": gpus, "sample_ms": round(ms, 1)} if gpus else None


SCHEMA = """CREATE TABLE IF NOT EXISTS gpu_samples(
  ts REAL NOT NULL, idx INTEGER NOT NULL, name TEXT, mem_used_mb REAL, mem_total_mb REAL, temp_c REAL, power_w REAL, util_pct REAL, sample_ms REAL);
CREATE INDEX IF NOT EXISTS ix_gpu_ts ON gpu_samples(ts);"""


class GpuStore:
    def __init__(self, path: Path | str):
        self.path = Path(path)

    def _conn(self) -> sqlite3.Connection:
        c = open_db(self.path)
        c.row_factory = sqlite3.Row
        c.executescript(SCHEMA)
        return c

    def last_ts(self) -> float:
        if not self.path.exists():
            return 0.0
        c = self._conn()
        try:
            r = c.execute("SELECT MAX(ts) FROM gpu_samples").fetchone()
            return float(r[0] or 0.0)
        finally:
            c.close()

    def add(self, s: dict) -> None:
        c = self._conn()
        try:
            c.executemany("INSERT INTO gpu_samples VALUES(?,?,?,?,?,?,?,?,?)",
                          [(s["ts"], g["index"], g["name"], g["mem_used_mb"], g["mem_total_mb"], g["temp_c"], g["power_w"], g["util_pct"], s["sample_ms"])
                           for g in s["gpus"]])
            c.execute("DELETE FROM gpu_samples WHERE ts < ?", (s["ts"] - RETENTION_S,))
            c.commit()
        finally:
            c.close()

    def rows(self, since: float, limit: int = 50_000) -> list[dict]:
        """Filas para las métricas: la GPU 0 (la que usa Ollama por defecto) con vram % ya calculado."""
        if not self.path.exists():
            return []
        c = self._conn()
        try:
            out = []
            for r in c.execute("SELECT * FROM gpu_samples WHERE ts>=? AND idx=0 ORDER BY ts DESC LIMIT ?", (since, limit)):
                d = dict(r)
                d["vram_pct"] = (100.0 * d["mem_used_mb"] / d["mem_total_mb"]) if d["mem_used_mb"] is not None and d["mem_total_mb"] else None
                out.append(d)
            return out
        finally:
            c.close()


def take_and_store(store: GpuStore, run=None, force: bool = False) -> dict:
    """Toma una muestra (respetando MIN_GAP_S) y la guarda. {"available": bool, "sample": …, "throttled": bool}."""
    if not force and time.time() - store.last_ts() < MIN_GAP_S:
        return {"available": True, "sample": None, "throttled": True}
    s = sample(run)
    if s is None:
        return {"available": False, "sample": None, "throttled": False}
    store.add(s)
    return {"available": True, "sample": s, "throttled": False}
