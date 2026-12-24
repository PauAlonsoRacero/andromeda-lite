"""load_profile.py — perfil de carga FIJO por modelo (maestro 1.2 §9.8.3).

Sospecha de la investigación (solo vio títulos de posts; NO verificada contra un Ollama real): si dos peticiones al mismo
modelo piden `num_ctx` o `keep_alive` distintos, Ollama puede descargar y volver a cargar el modelo. En este repo ocurría:
el chat usa `num_ctx` por VRAM, el agente `choice.num_ctx`, las llamadas auxiliares 2048/4096 y el calentamiento no pedía
ninguno. Un modelo de 14B que se recarga a cada título de conversación cuesta decenas de segundos.

Política (conservadora y explicable):
  · Cada modelo tiene UN perfil `(num_ctx, keep_alive)` fijado por la primera petición que lo carga.
  · Una petición que pide MENOS contexto usa el del perfil (sin recarga; solo gasta algo más de KV que ya está reservado).
  · Una que pide MÁS lo sube una vez (una recarga, registrada) y el perfil nuevo pasa a ser el fijo.
  · `keep_alive` es siempre el del perfil (`ANDROMEDA_KEEP_ALIVE`, por defecto 30m).
  · Se apaga con ANDROMEDA_LOAD_PROFILE=0.
Los cambios del perfil quedan en `history` para el panel de salud ("recarga esperada por subir num_ctx").
"""
from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass, field

log = logging.getLogger("andromeda.load_profile")

DEFAULT_KEEP_ALIVE = "30m"


def enabled() -> bool:
    return os.environ.get("ANDROMEDA_LOAD_PROFILE", "1").strip().lower() not in ("0", "false", "no", "off")


def keep_alive_default() -> str:
    return (os.environ.get("ANDROMEDA_KEEP_ALIVE") or DEFAULT_KEEP_ALIVE).strip()


RUNNER_KEYS = ("num_batch", "num_thread", "num_gpu")     # opciones de carga: si cambian entre peticiones, Ollama recarga


@dataclass
class Profile:
    model: str
    num_ctx: int | None
    keep_alive: str
    runner: dict = field(default_factory=dict)            # K1/Q7: num_batch/num_thread/num_gpu fijados por la 1.ª petición
    cap: int | None = None                                # K1: contexto máximo que cabe con pesos + caché KV (kv_budget)
    since: float = field(default_factory=time.time)
    history: list[dict] = field(default_factory=list)


class LoadProfiles:
    def __init__(self) -> None:
        self._p: dict[str, Profile] = {}
        self._caps: dict[str, int] = {}
        self._lock = threading.Lock()

    def set_cap(self, model: str, cap: int | None) -> None:
        """K1: tope de num_ctx por memoria (pesos + caché KV). Si el perfil ya superaba el tope, se baja (una recarga)."""
        if not model or not cap:
            return
        with self._lock:
            self._caps[model] = int(cap)
            prof = self._p.get(model)
            if prof is not None and prof.num_ctx and prof.num_ctx > cap:
                prof.history.append({"ts": time.time(), "event": "tope KV", "from": prof.num_ctx, "to": int(cap)})
                prof.num_ctx = int(cap)

    def get(self, model: str) -> Profile | None:
        return self._p.get(model)

    def reset(self, model: str | None = None) -> None:
        with self._lock:
            if model is None:
                self._p.clear()
                self._caps.clear()
            else:
                self._p.pop(model, None)
                self._caps.pop(model, None)

    def apply(self, model: str, options: dict | None, keep_alive: str | int | None = None, *, dynamic: bool = False) -> tuple[dict, str]:
        """Devuelve (opciones, keep_alive) con el perfil fijo aplicado. No toca nada si está desactivado."""
        opts = dict(options or {})
        ka = str(keep_alive) if keep_alive is not None else keep_alive_default()
        if not enabled() or not model:
            return opts, ka
        want = opts.get("num_ctx")
        want = int(want) if isinstance(want, (int, float)) and want > 0 else None
        with self._lock:
            cap = self._caps.get(model)
            if want is not None and cap and want > cap:
                want = cap                                        # K1: nunca más de lo que cabe
            prof = self._p.get(model)
            if prof is None:
                prof = Profile(model, want, keep_alive_default())
                prof.runner = {k: opts[k] for k in RUNNER_KEYS if k in opts}
                self._p[model] = prof
                prof.history.append({"ts": prof.since, "event": "fijado", "num_ctx": want, **prof.runner})
            elif want is not None and (prof.num_ctx is None or want > prof.num_ctx or (dynamic and want != prof.num_ctx)):
                event = "bajada" if prof.num_ctx is not None and want < prof.num_ctx else "subida"
                prof.history.append({"ts": time.time(), "event": event, "from": prof.num_ctx, "to": want})
                log.info("perfil de %s: num_ctx %s → %s (una recarga esperada)", model, prof.num_ctx, want)
                prof.num_ctx = want
            for k in RUNNER_KEYS:                                 # Q7/K1: mismas opciones de carga en chat, agente y auxiliares
                if k in prof.runner:
                    opts[k] = prof.runner[k]
                elif k in opts:
                    prof.runner[k] = opts[k]
            if prof.num_ctx is not None:
                opts["num_ctx"] = prof.num_ctx
            return opts, prof.keep_alive

    def snapshot(self) -> list[dict]:
        with self._lock:
            return [{"model": p.model, "num_ctx": p.num_ctx, "keep_alive": p.keep_alive, "since": p.since,
                     "runner": dict(p.runner), "tope_kv": self._caps.get(p.model),
                     "changes": list(p.history[-5:])} for p in self._p.values()]


PROFILES = LoadProfiles()
