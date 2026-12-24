"""core/resource_budget.py — presupuesto compartido de recursos (POST-OPS-01).

Una sola autoridad para que el trabajo de fondo (reindexado de embeddings, indexación de proyectos…) no degrade lo interactivo:
  · prioridad: lo interactivo (`interactive()`) nunca se bloquea; el trabajo de fondo (`try_background`) cede mientras haya algo
    interactivo en curso, respeta un tope de concurrencia por tipo y se pausa si hay presión MEDIDA.
  · honestidad: una métrica no disponible (`None`) no se inventa: la presión es «unknown» y no pausa por sí sola. Los umbrales de
    CPU/RAM son por plataforma (`PLATFORM_THRESHOLDS`, vacíos hasta calibrarlos en hardware real); no hay umbral universal.
  · disco: `check_disk` rechaza una indexación/descarga que dejaría menos de la reserva libre; `needs_confirmation` avisa antes
    de descargas o reindexaciones grandes en vez de lanzarlas.
  · liberación: cada `Lease` se libera una sola vez (también al cancelar) y `cancel_background()` libera varias a la vez.
Lite usa un solo LLM activo (DECISIONES-maestro-ver4.2): los embeddings no cuentan como LLM, pero sí como trabajo de fondo.
"""
from __future__ import annotations

import shutil
import sys
import threading
from collections.abc import Callable
from contextlib import contextmanager

GIB = 1024 ** 3
DISK_RESERVE_BYTES = 1 * GIB            # reserva mínima libre tras una escritura grande (valor prudente, no calibrado)
CONFIRM_BYTES = 1 * GIB                 # por encima se pregunta antes de descargar o reindexar
DEFAULT_BACKGROUND = {"embed": 1, "index": 1}

# {plataforma: {"cpu_pct": X, "mem_pct": Y}}. VACÍO a propósito: sin calibrar en hardware real no se pausa por CPU/RAM.
PLATFORM_THRESHOLDS: dict[str, dict[str, float]] = {}


class Lease:
    def __init__(self, budget: ResourceBudget, kind: str):
        self._b, self.kind, self._done = budget, kind, False

    def release(self) -> None:
        if not self._done:
            self._done = True
            self._b._release(self)

    def __enter__(self) -> Lease:
        return self

    def __exit__(self, *exc) -> None:
        self.release()


class ResourceBudget:
    def __init__(self, *, limits: dict[str, int] | None = None, snapshot: Callable[[], dict | None] | None = None,
                 thresholds: dict[str, float] | None = None, gate: Callable[..., str | None] | None = None):
        self._gate = gate                                            # PMN-025: política de energía/suspensión (None = sin puerta)
        self.limits = {**DEFAULT_BACKGROUND, **(limits or {})}
        self._snapshot = snapshot
        self._thresholds = thresholds if thresholds is not None else PLATFORM_THRESHOLDS.get(sys.platform, {})
        self._lock = threading.Lock()
        self._interactive = 0
        self._leases: dict[str, list[Lease]] = {}

    # ── lo interactivo ──────────────────────────────────────────────────────
    @contextmanager
    def interactive(self):
        with self._lock:
            self._interactive += 1
        try:
            yield
        finally:
            with self._lock:
                self._interactive = max(0, self._interactive - 1)

    def interactive_active(self) -> int:
        with self._lock:
            return self._interactive

    # ── presión medida ──────────────────────────────────────────────────────
    def pressure(self) -> dict:
        """{"level": ok|high|unknown, "reasons": [...]}. `unknown` si no hay métricas o no hay umbral calibrado para esta plataforma."""
        try:
            s = self._snapshot() if self._snapshot else None
        except Exception:                                            # noqa: BLE001 — un sensor roto no inventa datos
            s = None
        if not s:
            return {"level": "unknown", "reasons": ["metricas_no_disponibles"]}
        medidas = {"cpu_pct": (s.get("cpu") or {}).get("total_pct"), "mem_pct": (s.get("mem") or {}).get("used_pct")}
        altos, vistos = [], 0
        for k, lim in self._thresholds.items():
            v = medidas.get(k)
            if v is None:
                continue
            vistos += 1
            if v >= lim:
                altos.append(k)
        if altos:
            return {"level": "high", "reasons": altos}
        if not vistos:
            return {"level": "unknown", "reasons": ["umbral_no_calibrado" if not self._thresholds else "metricas_no_disponibles"]}
        return {"level": "ok", "reasons": []}

    # ── trabajo de fondo ────────────────────────────────────────────────────
    def background_blocked(self, kind: str) -> str | None:
        """Motivo por el que NO debería arrancar/continuar trabajo de fondo de este tipo, o None."""
        if self.interactive_active():
            return "interactivo_en_curso"
        if self._gate and (r := self._gate(kind)):
            return r
        if self.pressure()["level"] == "high":
            return "presion_alta"
        with self._lock:
            if len(self._leases.get(kind, [])) >= self.limits.get(kind, 1):
                return "limite_de_concurrencia"
        return None

    def try_background(self, kind: str, *, user_initiated: bool = False) -> Lease | None:
        """`user_initiated`: la pidió la persona (p. ej. «Revisar ahora»); la política de batería no la frena (la suspensión sí)."""
        if self._gate and self._gate(kind, user_initiated=user_initiated):
            return None
        with self._lock:
            if self._interactive or len(self._leases.get(kind, [])) >= self.limits.get(kind, 1):
                return None
        if self.pressure()["level"] == "high":
            return None
        with self._lock:                                             # se vuelve a comprobar: otro hilo pudo entrar entre medias
            if self._interactive or len(self._leases.get(kind, [])) >= self.limits.get(kind, 1):
                return None
            lease = Lease(self, kind)
            self._leases.setdefault(kind, []).append(lease)
            return lease

    def _release(self, lease: Lease) -> None:
        with self._lock:
            lst = self._leases.get(lease.kind, [])
            if lease in lst:
                lst.remove(lease)

    def cancel_background(self, kind: str | None = None) -> int:
        """Libera todos los leases (de un tipo o de todos). Idempotente. Devuelve cuántos liberó."""
        with self._lock:
            todos = [ls for k, v in self._leases.items() if kind in (None, k) for ls in list(v)]
        for ls in todos:
            ls.release()
        return len(todos)

    def active(self) -> dict[str, int]:
        with self._lock:
            return {k: len(v) for k, v in self._leases.items() if v}


def check_disk(path, needed_bytes: int, *, reserve: int = DISK_RESERVE_BYTES, usage=shutil.disk_usage) -> dict:
    """¿Cabe `needed_bytes` dejando `reserve` libre? Si el disco no se puede medir: ok=None (no se inventa) y no se bloquea."""
    try:
        libre = int(usage(str(path)).free)
    except (OSError, ValueError):
        return {"ok": None, "free": None, "reason": "disco_no_medible"}
    ok = libre - max(0, int(needed_bytes)) >= reserve
    return {"ok": ok, "free": libre, "reason": None if ok else "disco_insuficiente"}


def needs_confirmation(estimated_bytes: int | None, *, threshold: int = CONFIRM_BYTES) -> dict:
    """Descargas o reindexaciones grandes: se pregunta antes y se explica. Tamaño desconocido → se pregunta."""
    if estimated_bytes is None:
        return {"ask": True, "message": "No se conoce el tamaño de la operación; confirma antes de continuar."}
    if estimated_bytes >= threshold:
        return {"ask": True, "message": f"La operación necesita unos {estimated_bytes / GIB:.1f} GiB; confirma antes de continuar."}
    return {"ask": False, "message": ""}


def _sample() -> dict | None:
    try:
        from app.hardware.sysmon import SAMPLER
        return SAMPLER.ring[-1] if SAMPLER.ring else None            # la última muestra ya tomada; no se muestrea aquí
    except Exception:                                                # noqa: BLE001
        return None


def _power_gate(kind: str, *, user_initiated: bool = False) -> str | None:
    from app.core.power_policy import POLICY
    return POLICY.background_blocked(kind, user_initiated=user_initiated)


BUDGET = ResourceBudget(snapshot=_sample, gate=_power_gate)
