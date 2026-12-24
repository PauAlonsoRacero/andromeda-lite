"""core/power_policy.py — PMN-025: política de trabajo de fondo según energía (batería/enchufado) y suspensión.

Lógica PURA con reloj monotónico inyectable (`clock`); no presupone ninguna API del sistema: las fuentes de energía se detectan
por *feature detection* (`detect_providers`) y una fuente que falle o no exista deja el estado en «unknown», que NO bloquea
(honestidad: sin dato no se inventa una pausa; mismo criterio que `resource_budget.pressure`).

  · Estado: fuente (`ac`|`battery`|`unknown`), porcentaje opcional, `suspended` y un asentamiento tras despertar
    (`wake_grace_s`, con el reloj monotónico) durante el cual NO arranca trabajo de fondo: evita ráfagas al reanudar.
  · Las duraciones usan solo `clock` (monotónico). La hora de pared solo se usa en `wall_gap_suspend`, para DETECTAR una
    suspensión que el SO no avisó (la pared avanza más que el monotónico).
  · Solo puede BLOQUEAR trabajo de fondo; nunca lo interactivo ni lo pedido por la persona (`user_initiated`), salvo suspensión.
  · `dedupe_due` colapsa las revisiones vencidas durante la suspensión en UNA por clave y las escalona (`stagger_s`).
  · Sin permisos nuevos: solo decide cuándo NO trabajar en segundo plano.
"""
from __future__ import annotations

import shutil
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

DEFAULTS = {"pause_on_battery": True, "min_battery_pct": 20, "wake_grace_s": 60, "stagger_s": 30,
            "kinds": ("memory_review", "embed", "index")}
SOURCES = ("ac", "battery", "unknown")
EVENTS = ("suspend", "resume", "ac", "battery")


def clean_config(cfg: dict | None) -> dict:
    """Configuración saneada: valores fuera de rango o de tipo erróneo vuelven al valor por defecto."""
    c = dict(DEFAULTS)
    cfg = cfg if isinstance(cfg, dict) else {}
    if isinstance(cfg.get("pause_on_battery"), bool):
        c["pause_on_battery"] = cfg["pause_on_battery"]
    for k, lo, hi in (("min_battery_pct", 0, 100), ("wake_grace_s", 0, 3600), ("stagger_s", 0, 3600)):
        v = cfg.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= v <= hi:
            c[k] = v
    if isinstance(cfg.get("kinds"), (list, tuple)):
        c["kinds"] = tuple(str(x) for x in cfg["kinds"])
    return c


def wall_gap_suspend(wall_prev: float, wall_now: float, mono_prev: float, mono_now: float, threshold_s: float = 30.0) -> bool:
    """¿Hubo una suspensión que el SO no notificó? La pared avanza más que el monotónico. Heurística: solo un indicio."""
    return ((wall_now - wall_prev) - (mono_now - mono_prev)) > threshold_s


class PowerPolicy:
    def __init__(self, *, clock: Callable[[], float] = time.monotonic, config: dict | None = None):
        self._clock = clock
        self._cfg = clean_config(config)
        self._lock = threading.Lock()
        self._source = "unknown"
        self._pct: float | None = None
        self._suspended = False
        self._resumed_at: float | None = None
        self._suspended_at: float | None = None
        self.last_event = ""

    def configure(self, cfg: dict | None) -> dict:
        with self._lock:
            self._cfg = clean_config(cfg)
            return dict(self._cfg)

    @property
    def config(self) -> dict:
        return dict(self._cfg)

    # ── eventos y lecturas (el llamante decide de dónde salen; aquí no se asume ninguna API) ──
    def set_power(self, source: str, pct: float | None = None) -> None:
        """Lectura reconciliada. Fuente desconocida o porcentaje absurdo → unknown / None."""
        with self._lock:
            self._source = source if source in SOURCES else "unknown"
            ok = isinstance(pct, (int, float)) and not isinstance(pct, bool) and 0 <= pct <= 100
            self._pct = float(pct) if ok else None

    def on_suspend(self) -> None:
        with self._lock:
            if not self._suspended:
                self._suspended, self._suspended_at = True, self._clock()
            self.last_event = "suspend"

    def on_resume(self) -> None:
        with self._lock:
            if self._suspended:
                self._suspended = False
                self._resumed_at = self._clock()
            self.last_event = "resume"

    def handle_event(self, event: str, pct: float | None = None) -> bool:
        """Evento nativo (o inferido) → estado. False si el evento no se conoce (se ignora, no se adivina)."""
        if event == "suspend":
            self.on_suspend()
        elif event == "resume":
            self.on_resume()
        elif event in ("ac", "battery"):
            self.set_power(event, pct if pct is not None else self._pct)
            self.last_event = event
        else:
            return False
        return True

    # ── decisión ──
    def _settling_left(self) -> float:
        if self._resumed_at is None:
            return 0.0
        return max(0.0, self._resumed_at + self._cfg["wake_grace_s"] - self._clock())

    def background_blocked(self, kind: str, *, user_initiated: bool = False) -> str | None:
        """Motivo por el que NO debe arrancar trabajo de fondo de este tipo, o None. Nunca bloquea por «unknown»."""
        with self._lock:
            if self._suspended:
                return "suspendido"
            if user_initiated or kind not in self._cfg["kinds"]:
                return None
            if self._settling_left() > 0:
                return "reanudando"
            if self._source == "battery" and self._cfg["pause_on_battery"]:
                return "bateria"
            if self._source == "battery" and self._pct is not None and self._pct < self._cfg["min_battery_pct"]:
                return "bateria_baja"
            return None

    def snapshot(self) -> dict:
        """Estado visible (sin secretos): lo que la persona ve como «en pausa por batería»."""
        with self._lock:
            left = self._settling_left()
            reason = None
            if self._suspended:
                reason = "suspendido"
            elif left > 0:
                reason = "reanudando"
            elif self._source == "battery" and self._cfg["pause_on_battery"]:
                reason = "bateria"
            return {"source": self._source, "battery_pct": self._pct, "suspended": self._suspended, "settling_s": round(left, 1),
                    "paused_reason": reason, "last_event": self.last_event, "config": {**self._cfg, "kinds": list(self._cfg["kinds"])}}

    def dedupe_due(self, due: list[tuple[str, float]], *, now: float | None = None) -> list[dict]:
        """Revisiones vencidas durante la suspensión → UNA por clave (la más antigua marca la antigüedad), escalonadas:
        la primera tras el asentamiento y las demás separadas `stagger_s`. Devuelve [{key, overdue_s, not_before}].
        No ejecuta nada ni repite acciones: solo planifica cuándo es elegible cada clave."""
        t = self._clock() if now is None else now
        por_clave: dict[str, float] = {}
        for key, due_at in due:
            por_clave[key] = min(due_at, por_clave.get(key, due_at))
        with self._lock:
            base = t + self._settling_left()
            gap = self._cfg["stagger_s"]
        return [{"key": k, "overdue_s": max(0.0, t - d), "not_before": base + i * gap}
                for i, (k, d) in enumerate(sorted(por_clave.items(), key=lambda kv: (kv[1], kv[0])))]


# ── feature detection de fuentes de energía (nada se presupone: cada sonda puede no existir) ──
def _psutil_probe() -> tuple[str, float | None] | None:
    try:
        import psutil
        f = getattr(psutil, "sensors_battery", None)
        if f is None:
            return None
        b = f()
        if b is None:                                   # equipo sin batería: no es «batería»
            return ("ac", None)
        return ("ac" if b.power_plugged else "battery", float(b.percent))
    except Exception:                                   # noqa: BLE001
        return None


def _sysfs_probe(root: str = "/sys/class/power_supply") -> tuple[str, float | None] | None:
    try:
        p = Path(root)
        if not p.is_dir():
            return None
        mains = [d for d in p.iterdir() if (d / "type").is_file() and (d / "type").read_text(encoding="utf-8").strip() == "Mains"]
        if not mains:
            return None
        online = any((d / "online").read_text(encoding="utf-8").strip() == "1" for d in mains if (d / "online").is_file())
        return ("ac" if online else "battery", None)
    except Exception:                                   # noqa: BLE001
        return None


def detect_providers(platform: str | None = None, which: Callable[[str], str | None] = shutil.which) -> dict[str, bool]:
    """Qué fuentes existen en ESTA instalación. Información de diagnóstico, no una promesa de soporte."""
    plat = platform or sys.platform
    try:
        import psutil
        ps = hasattr(psutil, "sensors_battery")
    except Exception:                                   # noqa: BLE001
        ps = False
    return {"psutil.sensors_battery": ps, "sysfs_power_supply": plat.startswith("linux") and Path("/sys/class/power_supply").is_dir(),
            "pmset": plat == "darwin" and bool(which("pmset"))}


def read_power(probes: list[Callable[[], tuple[str, float | None] | None]] | None = None) -> tuple[str, float | None]:
    """Primera sonda que responde; ninguna → ('unknown', None)."""
    for probe in (probes if probes is not None else [_psutil_probe, _sysfs_probe]):
        try:
            r = probe()
        except Exception:                               # noqa: BLE001
            r = None
        if r and r[0] in SOURCES:
            return r
    return ("unknown", None)


def refresh(policy: PowerPolicy, probes=None) -> dict:
    """Reconcilia la energía con una lectura nueva (no toca el estado de suspensión)."""
    src, pct = read_power(probes)
    policy.set_power(src, pct)
    return policy.snapshot()


POLICY = PowerPolicy()
