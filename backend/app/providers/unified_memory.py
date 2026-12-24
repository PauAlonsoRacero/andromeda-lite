"""Memoria unificada de Apple Silicon (lote M1, Andromeda Lite 1.2).

En un Mac la RAM y la «VRAM» son la misma memoria y macOS la gestiona de forma
dinámica. Las señales del PC x86 no valen aquí:

  · el porcentaje de swap es «usado / fichero de swap actual» (el fichero crece y
    se encoge solo): 52 % puede ser 1 GB de 2 GB y no significar nada;
  · «available» baja cuando Ollama carga un modelo, aunque Lite lo descargará
    justo antes de cargar el siguiente.

Las señales útiles son la presión de memoria del propio sistema
(`kern.memorystatus_vm_pressure_level`) y los page-outs sostenidos.

Solo se activa en macOS Apple Silicon: en Windows y Linux `is_active()` es
False y el resto de Andromeda se comporta como antes.

Valores numéricos: salen de `config/hardware_policies.yaml` (sección
`unified_memory`). `_DEFAULTS` es solo la copia de seguridad si el yaml falta.
NUNCA se ejecuta `sudo sysctl`: solo se LEE `sysctl -n`.
"""
from __future__ import annotations

import logging
import os
import platform
import threading
import time
from collections import deque
from typing import Any, Iterable

logger = logging.getLogger("andromeda.unified_memory")

from app.providers.memory_profile import BYTES_PER_GB, BYTES_PER_GIB, BYTES_PER_MB   # una sola definición de unidades

# Niveles de presión de macOS (kern.memorystatus_vm_pressure_level).
PRESSURE_NORMAL, PRESSURE_WARN, PRESSURE_CRITICAL = "normal", "aviso", "critica"
_PRESSURE_BY_SYSCTL = {1: PRESSURE_NORMAL, 2: PRESSURE_WARN, 4: PRESSURE_CRITICAL}

# Copia de seguridad de la sección `unified_memory` del yaml.
_DEFAULTS: dict[str, Any] = {
    "gpu_fraction": 0.779,            # PROVISIONAL hasta M2: medido en M4 Max 48 GiB (Metal = 37,4 GiB)
    "pressure_factor": {PRESSURE_NORMAL: 1.0, PRESSURE_WARN: 0.8, PRESSURE_CRITICAL: 0.6},
    "pageout_mb_s_sustained": 50.0,   # PROVISIONAL (pendiente de investigación Q3)
    "pageout_samples": 3,             # muestras seguidas por encima del umbral
    "pageout_factor": 0.8,
    "pressure_cache_s": 2.0,
}
_cfg: dict[str, Any] = dict(_DEFAULTS)


def configure(section: dict | None) -> None:
    """Carga la sección `unified_memory` del yaml (los huecos se rellenan con `_DEFAULTS`)."""
    global _cfg
    merged = dict(_DEFAULTS)
    merged["pressure_factor"] = dict(_DEFAULTS["pressure_factor"])
    for k, v in (section or {}).items():
        if k == "pressure_factor" and isinstance(v, dict):
            merged["pressure_factor"].update({str(a): float(b) for a, b in v.items()})
        elif k in merged:
            merged[k] = v
    _cfg = merged


def cfg() -> dict[str, Any]:
    return _cfg


def is_active() -> bool:
    """True solo en macOS con Apple Silicon."""
    return platform.system() == "Darwin" and platform.machine() == "arm64"


# ── presión de memoria ───────────────────────────────────────────────────────
_pressure_cache: dict[str, Any] = {"t": 0.0, "v": PRESSURE_NORMAL}


def _read_sysctl_pressure() -> int | None:
    """Lee el nivel de presión (solo lectura, sin sudo). None si no se puede.

    Primero por `sysctlbyname` (sin crear procesos: se llama cada pocos segundos);
    si falla, `sysctl -n`.
    """
    try:
        import ctypes
        import ctypes.util
        libc = ctypes.CDLL(ctypes.util.find_library("c"))
        val, size = ctypes.c_int(0), ctypes.c_size_t(ctypes.sizeof(ctypes.c_int))
        if libc.sysctlbyname(b"kern.memorystatus_vm_pressure_level", ctypes.byref(val), ctypes.byref(size), None, 0) == 0:
            return int(val.value)
    except Exception as exc:                                   # noqa: BLE001
        logger.debug("sysctlbyname no disponible: %s", exc)
    try:
        from app.platform_support.subprocess import silent_run
        r = silent_run(["/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level"],
                       capture_output=True, text=True, timeout=1.5)
        return int((r.stdout or "").strip())
    except Exception as exc:                                   # noqa: BLE001
        logger.debug("presión de memoria no disponible: %s", exc)
        return None


def pressure_level(*, use_cache: bool = True) -> str:
    """'normal' | 'aviso' | 'critica'. Si no se puede leer, 'normal' (no se castiga sin datos)."""
    now = time.monotonic()
    if use_cache and now - _pressure_cache["t"] < float(_cfg["pressure_cache_s"]):
        return _pressure_cache["v"]
    raw = _read_sysctl_pressure()
    value = _PRESSURE_BY_SYSCTL.get(raw, PRESSURE_NORMAL) if raw is not None else PRESSURE_NORMAL
    _pressure_cache.update(t=now, v=value)
    return value


# ── page-outs ────────────────────────────────────────────────────────────────
class PageoutMonitor:
    """Deriva MB/s de `psutil.swap_memory().sout` (contador ACUMULADO desde el arranque).

    Solo vale la diferencia entre muestras. `sustained()` exige varias muestras
    seguidas por encima del umbral, para no reaccionar a un pico aislado.
    """

    def __init__(self, clock=time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._last: tuple[float, int] | None = None
        self._rates: deque[float] = deque(maxlen=16)

    def feed(self, sout_bytes: int, now: float | None = None) -> float | None:
        t = self._clock() if now is None else now
        with self._lock:
            rate = None
            if self._last is not None and t > self._last[0]:
                delta = max(0, sout_bytes - self._last[1])
                rate = delta / BYTES_PER_MB / (t - self._last[0])
                self._rates.append(rate)
            self._last = (t, sout_bytes)
            return rate

    def sample(self) -> float | None:
        try:
            import psutil
            return self.feed(int(psutil.swap_memory().sout))
        except Exception:                                      # noqa: BLE001
            return None

    def last_rate(self) -> float:
        with self._lock:
            return self._rates[-1] if self._rates else 0.0

    def sustained(self, threshold_mb_s: float, samples: int) -> bool:
        with self._lock:
            tail = list(self._rates)[-max(1, int(samples)):]
        return len(tail) >= max(1, int(samples)) and all(r >= threshold_mb_s for r in tail)


PAGEOUTS = PageoutMonitor()


# ── presupuesto de GPU ───────────────────────────────────────────────────────
def gpu_budget_gb(total_gb: float) -> float:
    """Techo de memoria para la GPU. PROVISIONAL hasta M2 (lectura robusta del límite de Metal).

    `ANDROMEDA_HOST_VRAM_GB` manda sobre todo (ya existía para el resto de la app).
    """
    env = os.environ.get("ANDROMEDA_HOST_VRAM_GB")
    if env:
        try:
            v = float(env)
            if v > 0:
                return round(min(v, total_gb) if total_gb else v, 2)
        except ValueError:
            pass
    return round(total_gb * float(_cfg["gpu_fraction"]), 2)


def pressure_factor(level: str, pageouts_sustained: bool = False) -> float:
    """Factor (≤1) que reduce el presupuesto: solo con presión != normal o page-outs sostenidos."""
    f = float(_cfg["pressure_factor"].get(level, 1.0))
    if pageouts_sustained:
        f = min(f, float(_cfg["pageout_factor"]))
    return f


# ── instantánea ──────────────────────────────────────────────────────────────
def _same_model(a: str, b: str) -> bool:
    a, b = (a or "").lower(), (b or "").lower()
    return a == b or a == b + ":latest" or b == a + ":latest"


def resident_gib(items: Iterable[dict]) -> float:
    """Suma `en_vram_gb` (GB decimales de single_model.loaded) y lo pasa a GiB."""
    return sum(float(i.get("en_vram_gb") or 0) for i in items) * BYTES_PER_GB / BYTES_PER_GIB


def build_snapshot(*, total_gb: float, available_gb: float, pressure: str, pageouts_mb_s: float,
                   pageouts_sustained: bool, resident_llms: list[dict] | None,
                   target_model: str | None = None) -> dict:
    """Construye la instantánea a partir de datos ya medidos (función pura, fácil de probar).

    `resident_llms`: lista de {'nombre', 'en_vram_gb'} de los LLM (no embeddings) cargados.
    `target_model`: el que se va a usar; ese NO se considera descargable.
    """
    budget = gpu_budget_gb(total_gb)
    llms = resident_llms or []
    resident = resident_gib(llms)
    evictable = resident_gib(i for i in llms if not (target_model and _same_model(i.get("nombre", ""), target_model)))
    free_after = round(min(budget, available_gb + evictable), 2)
    return {
        "total_gb": round(total_gb, 2),
        "gpu_budget_gb": budget,
        "pressure": pressure,
        "pageouts_mb_s": round(pageouts_mb_s, 2),
        "pageouts_sustained": bool(pageouts_sustained),
        "resident_llm_gb": round(resident, 2),
        "evictable_gb": round(evictable, 2),
        "free_after_evict_gb": free_after,
        "budget_factor": pressure_factor(pressure, pageouts_sustained),
        "provisional_gpu_limit": True,
    }


def snapshot(resident_llms: list[dict] | None = None, target_model: str | None = None) -> dict | None:
    """Instantánea real del Mac; None fuera de macOS Apple Silicon (el llamador usa el camino de siempre)."""
    if not is_active():
        return None
    try:
        import psutil
        vm = psutil.virtual_memory()
        PAGEOUTS.sample()
        return build_snapshot(
            total_gb=vm.total / BYTES_PER_GIB, available_gb=vm.available / BYTES_PER_GIB,
            pressure=pressure_level(), pageouts_mb_s=PAGEOUTS.last_rate(),
            pageouts_sustained=PAGEOUTS.sustained(float(_cfg["pageout_mb_s_sustained"]), int(_cfg["pageout_samples"])),
            resident_llms=resident_llms, target_model=target_model)
    except Exception as exc:                                   # noqa: BLE001
        logger.debug("snapshot de memoria unificada no disponible: %s", exc)
        return None


def free_now_gb() -> float | None:
    """Memoria libre ahora para la GPU (sin contar lo descargable). None si no es un Mac."""
    if not is_active():
        return None
    try:
        import psutil
        return round(min(psutil.virtual_memory().available / BYTES_PER_GIB,
                         gpu_budget_gb(psutil.virtual_memory().total / BYTES_PER_GIB)), 1)
    except Exception:                                          # noqa: BLE001
        return None


async def snapshot_async(base_url: str, target_model: str | None = None) -> dict | None:
    """Como `snapshot()`, leyendo antes los LLM residentes de Ollama (`/api/ps`).

    En Lite hay un solo LLM a la vez y `single_model.ensure` descarga el anterior
    antes de cargar el siguiente: para saber si un modelo CABE, los LLM residentes
    cuentan como memoria libre (`target_model=None` los trata a todos como descargables).
    """
    if not is_active():
        return None
    llms: list[dict] = []
    try:
        from app.providers import single_model
        if single_model.enabled():
            llms = (await single_model.loaded(base_url)).get("llms") or []
    except Exception as exc:                                   # noqa: BLE001
        logger.debug("no se pudo leer /api/ps: %s", exc)
    return snapshot(llms, target_model)
