"""num_ctx estable por sesión (§4.3-2).

Se elige UNA vez al seleccionar el modelo (según memoria libre) y se mantiene: cambiarlo por mensaje
puede obligar a Ollama a recargar el modelo. La tabla de memoria→ventana es la de inference_tuning
(heurística propia, a calibrar con mediciones; no procede de la documentación de Ollama).
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field

from app.providers.inference_tuning import context_window

LOW_MEMORY_GB = 8.0
AGENT_RECOMMENDED = 65536              # Ollama recomienda ≥ 64k para agentes (documentación consultada en el prompt)


@dataclass(frozen=True)
class NumCtxChoice:
    model: str
    num_ctx: int
    warnings: tuple[str, ...] = field(default_factory=tuple)
    reductions: tuple[str, ...] = field(default_factory=tuple)


def choose_num_ctx(model: str, memory_gb: float, model_max_ctx: int | None = None,
                   fit_ctx: int | None = None, level: str | None = None, thinking: bool = False) -> NumCtxChoice:
    """`fit_ctx` (K1): contexto que cabe en la GPU con los pesos y la caché KV de ESTE modelo (context/kv_budget). Solo recorta.
    `level` (15-dic, context/ctx_policy): nivel de potencia; con él, el objetivo sale de la tabla por potencia y puede pasar del
    valor por memoria si se sabe que cabe. Sin nivel: el comportamiento de siempre."""
    ctx = context_window(memory_gb)
    avisos, reducciones = [], []
    if level:
        from app.context import ctx_policy
        ctx = ctx_policy.choose(model, level, memory_gb, model_max_ctx=model_max_ctx, fit_ctx=fit_ctx, thinking=thinking)["num_ctx"]
    if model_max_ctx and ctx > model_max_ctx:
        ctx = model_max_ctx
        avisos.append(f"El modelo solo admite {model_max_ctx} tokens de contexto.")
    if fit_ctx and ctx > fit_ctx:
        ctx = fit_ctx
        avisos.append(f"Con los pesos y la caché KV de este modelo solo caben {fit_ctx} tokens en la memoria de GPU.")
    if ctx < AGENT_RECOMMENDED:
        avisos.append(f"Contexto de {ctx} tokens (Ollama recomienda ≥ 64k para agentes): se prioriza lo esencial.")
    if memory_gb and memory_gb < LOW_MEMORY_GB:
        avisos.append("Poca memoria libre: no se sube el contexto a ciegas.")
        reducciones += ["menos herramientas expuestas (perfil de tarea)", "resultados de herramientas más cortos",
                        "compactar el historial antes"]
    return NumCtxChoice(model, ctx, tuple(avisos), tuple(reducciones))


class SessionNumCtx:
    """Fija el valor por modelo durante la sesión: llamadas repetidas devuelven el mismo número."""

    def __init__(self) -> None:
        self._fixed: dict[str, tuple[tuple, NumCtxChoice]] = {}
        self._lock = threading.Lock()

    def get(self, model: str, memory_gb: float, model_max_ctx: int | None = None, fit_ctx: int | None = None,
            level: str | None = None, thinking: bool = False) -> NumCtxChoice:
        """Fijado por (modelo, nivel, razonamiento): el mismo nivel devuelve siempre el mismo número durante la sesión."""
        from app.context import ctx_policy

        clave = model if not level else f"{model}\x00{level}\x00{int(bool(thinking))}"
        signature = (model_max_ctx, fit_ctx,                # sin la memoria: cambiarla a mitad de sesión recargaría el modelo
                     ctx_policy.activo(), ctx_policy._forzado())
        with self._lock:
            cached = self._fixed.get(clave)
            if cached is None or cached[0] != signature:
                cached = signature, choose_num_ctx(model, memory_gb, model_max_ctx, fit_ctx, level, thinking)
                self._fixed[clave] = cached
            return cached[1]

    def reset(self, model: str | None = None) -> None:
        with self._lock:
            if model is None:
                self._fixed.clear()
            else:
                for k in [k for k in self._fixed if k == model or k.startswith(f"{model}\x00")]:
                    self._fixed.pop(k, None)
