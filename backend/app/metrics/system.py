"""system.py — Memoria y disco del equipo para el panel de recursos de MLOps (1.3).

Lectura en vivo, sin sondeo en segundo plano: solo se mide cuando la pantalla lo pide. Los tamaños de carpetas se calculan con un
recorrido acotado (máx. 50 000 archivos, sin seguir enlaces) y se guardan 2 minutos, porque recorrer miles de archivos en cada
lectura costaría más que lo que se quiere medir. Un dato que no se pudo leer es None (no 0).
"""
from __future__ import annotations

import os
import time
from pathlib import Path

MAX_FILES = 50_000
CACHE_S = 120.0
_cache: dict[str, tuple[float, dict]] = {}


def dir_size(path: Path, *, max_files: int = MAX_FILES) -> dict:
    """{bytes, files, partial}: suma de tamaños; `partial` si se cortó por el tope. No sigue enlaces simbólicos."""
    total = files = 0
    partial = False
    stack = [str(path)]
    while stack and not partial:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        if e.is_symlink():
                            continue
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        elif e.is_file(follow_symlinks=False):
                            total += e.stat(follow_symlinks=False).st_size
                            files += 1
                            if files >= max_files:
                                partial = True
                                break
                    except OSError:
                        continue
        except OSError:
            continue
    return {"bytes": total, "files": files, "partial": partial}


def cached_dir_size(path: Path, now: float | None = None) -> dict | None:
    if not path.exists():
        return None
    now = time.monotonic() if now is None else now
    key = str(path)
    hit = _cache.get(key)
    if hit and now - hit[0] < CACHE_S:
        return hit[1]
    v = dir_size(path)
    _cache[key] = (now, v)
    return v


def ollama_models_dir() -> Path:
    env = os.environ.get("OLLAMA_MODELS")
    return Path(env) if env else Path.home() / ".ollama" / "models"


def sample(data_dir: Path, *, models_dir: Path | None = None, psutil_mod=None, facts: int | None = None) -> dict:
    """Una lectura ahora mismo. `psutil_mod` inyectable para pruebas."""
    t0 = time.perf_counter()
    out: dict = {"ram": None, "swap": None, "disk": None, "process_rss": None}
    try:
        ps = psutil_mod or __import__("psutil")
    except ImportError:
        ps = None
    if ps is not None:
        try:
            vm = ps.virtual_memory()
            out["ram"] = {"total": int(vm.total), "available": int(vm.available), "used_pct": float(vm.percent)}
        except Exception:                                   # noqa: BLE001
            pass
        try:
            sw = ps.swap_memory()
            out["swap"] = {"total": int(sw.total), "used_pct": float(sw.percent)} if sw.total else {"total": 0, "used_pct": None}
        except Exception:                                   # noqa: BLE001
            pass
        try:
            out["process_rss"] = int(ps.Process().memory_info().rss)
        except Exception:                                   # noqa: BLE001
            pass
        try:
            du = ps.disk_usage(str(data_dir if Path(data_dir).exists() else Path(data_dir).anchor or "/"))
            out["disk"] = {"total": int(du.total), "free": int(du.free), "used_pct": float(du.percent), "free_pct": round(100.0 * du.free / du.total, 1) if du.total else None}
        except Exception:                                   # noqa: BLE001
            pass
    out["data"] = cached_dir_size(Path(data_dir))
    out["models"] = cached_dir_size(models_dir or ollama_models_dir())
    out["facts"] = facts
    out["sample_ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
    return out
