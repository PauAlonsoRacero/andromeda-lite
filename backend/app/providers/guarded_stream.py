"""guarded_stream.py — respuestas sin tope fijo de tokens, con dos protecciones que sí tienen motivo.

El límite de una respuesta es lo que cabe en la ventana del modelo (`gen_limits`). Lo que un tope fijo evitaba a ciegas se detecta:
  · Bucle: el modelo repite el mismo texto (como el LoopDetectionService de Gemini CLI). Se corta en segundos, no al llenar la ventana.
  · Pensar sin responder: lo pensado gasta de la misma ventana que la respuesta. Al llegar a su parte, o si piensa en bucle, se
    repite la petición sin razonar para que siempre haya respuesta.
"""
from __future__ import annotations

from contextlib import aclosing, asynccontextmanager

THINK_MAX = 32_768            # el presupuesto de razonamiento más alto que documenta Gemini 2.5 Pro
THINK_SHARE = 0.5             # al menos la mitad del hueco queda para la respuesta
LOOP = "loop"

_CHUNK, _TIMES, _GAP = 50, 10, 250          # los valores de Gemini CLI: 50 caracteres, 10 veces, a ≤ 5 trozos de distancia
_TAIL, _PERIOD = 2_000, 400                 # repetición exacta: vale también dentro de código
_EVERY = 200


class LoopGuard:
    """`feed(texto)` → True cuando el final de lo generado es una repetición. `loose` añade la regla aproximada (solo prosa)."""

    def __init__(self, *, loose: bool) -> None:
        self.loose, self._tail, self._new = loose, "", 0

    def feed(self, text: str) -> bool:
        self._tail = (self._tail + text)[-5_000:]
        self._new += len(text)
        if self._new < _EVERY:
            return False
        self._new = 0
        return self._exact() or (self.loose and self._chunk())

    def _exact(self) -> bool:
        t = self._tail[-_TAIL:]
        if len(t) < _TAIL or len(set(t)) < 4:            # líneas de guiones, ceros o espacios: no es un bucle del modelo
            return False
        p = t.rfind(t[-_CHUNK:], 0, len(t) - 1)
        period = len(t) - _CHUNK - p
        return p >= 0 and period <= _PERIOD and t[period:] == t[:-period]

    def _chunk(self) -> bool:
        piece, at, n = self._tail[-_CHUNK:], len(self._tail) - _CHUNK, 1
        if len(set(piece)) < 4:
            return False
        while n < _TIMES:
            prev = self._tail.rfind(piece, max(0, at - _GAP), at + _CHUNK - 1)
            if prev < 0:
                return False
            at, n = prev, n + 1
        return True


def think_budget(options: dict) -> int:
    return min(THINK_MAX, int((options.get("num_predict") or THINK_MAX / THINK_SHARE) * THINK_SHARE))


def _without_thinking(payload: dict) -> dict | None:
    from app.providers.reasoning import think_option

    quiet = think_option(payload.get("model"), "low")
    if not payload.get("think") or quiet is None or quiet == payload["think"]:
        return None
    return {**payload, "think": quiet}


@asynccontextmanager
async def _open(base: str, payload: dict, timeout):
    from app.providers import ollama_wire
    from app.providers.inference_backend import OllamaRequestError

    async with ollama_wire.stream(base, payload, timeout) as response:
        if response.status_code >= 400:
            await response.aread()                     # el cuerpo trae el motivo real del rechazo
            raise OllamaRequestError.from_response(response, payload.get("model"))
        response.raise_for_status()
        async with aclosing(ollama_wire.frames(response)) as frames:
            yield frames


async def frames(base: str, payload: dict, timeout):
    """Marcos de Ollama. Si corta por bucle, el último es `{"done": True, "done_reason": "loop"}`."""
    while payload is not None:
        thinking, answer = LoopGuard(loose=True), LoopGuard(loose=False)
        budget, thought, answered, again = think_budget(payload.get("options") or {}), 0, False, None
        async with _open(base, payload, timeout) as source:
            async for frame in source:
                message = frame.get("message") or {}
                text, idea = message.get("content") or "", message.get("thinking") or ""
                looped = False
                if idea and not answered:
                    thought += 1                       # Ollama manda un marco por token
                    looped = thinking.feed(idea)
                    if looped or thought >= budget:
                        again = _without_thinking(payload)
                        if again is not None:
                            break
                answered = answered or bool(text.strip())
                yield frame
                if frame.get("done"):
                    return
                if looped or (text and answer.feed(text)):
                    yield {"done": True, "done_reason": LOOP}
                    return
        payload = again
