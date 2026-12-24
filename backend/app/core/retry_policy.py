"""core/retry_policy.py — NEW-96: política de reintentos por clase con backoff+jitter, Retry-After y deadline global compartido.

Clases (`classify`):
  connect     la petición NO llegó a salir (ConnectError/ConnectTimeout/PoolTimeout) → se reintenta aunque no sea idempotente
  rate_limit  429 (o 503 con Retry-After): el servidor la RECHAZÓ → se reintenta respetando Retry-After
  timeout     lectura/escritura agotada: PUDO aplicarse → solo se reintenta si `idempotent`; si no, AmbiguousEffect
  disconnect  conexión cortada a mitad (RemoteProtocolError/ReadError/WriteError): igual que timeout
  auth        401 (AND-57): credenciales rechazadas; reintentar solo provoca tormenta → NO se reintenta y abre el breaker del endpoint
  fatal       todo lo demás (4xx, errores de programa): no se reintenta
Presupuesto: UN `Budget` (intentos totales + deadline monotónico) se comparte entre capas (SDK y runtime): un reintento anidado
gasta del mismo saldo, así 3 reintentos × 3 reintentos no se convierten en 9 llamadas. Si la espera necesaria (Retry-After o
backoff) no cabe en el deadline, se corta sin dormir. Las cifras de DEFAULT_RULES son un punto de partida, no un contrato.
Un efecto ambiguo NUNCA se reintenta aquí: pasa a reconciliación (agent/mas_tasks.TaskRepository.begin_effect/reconcile_effect).
"""
from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from email.utils import parsedate_to_datetime

import httpx


class RetryExhausted(Exception):
    """Sin intentos o sin tiempo en el presupuesto compartido."""


class CircuitOpen(Exception):
    """AND-57: el breaker de ESTE endpoint está abierto (fallos seguidos o 401): se falla rápido, sin llamar."""


class AmbiguousEffect(Exception):
    """El efecto pudo aplicarse (timeout/corte tras enviar) y la operación no es idempotente: reconciliar, no repetir."""


@dataclass(frozen=True)
class Rule:
    retry: bool
    base: float
    cap: float
    ambiguous: bool          # ¿pudo aplicarse el efecto?


DEFAULT_RULES: dict[str, Rule] = {
    "connect": Rule(True, 0.5, 8.0, False),
    "rate_limit": Rule(True, 1.0, 30.0, False),
    "timeout": Rule(True, 0.5, 8.0, True),
    "disconnect": Rule(True, 0.5, 8.0, True),
    "auth": Rule(False, 0.0, 0.0, False),
    "fatal": Rule(False, 0.0, 0.0, False),
}
_BREAKER_CLASSES = ("connect", "rate_limit", "timeout", "disconnect", "auth")


class CircuitBreaker:
    """AND-57: breaker POR ENDPOINT (nunca global). `threshold` fallos seguidos abren ese endpoint `cooldown` s; un 401 lo abre
    de inmediato. Pasado el cooldown deja pasar UNA llamada de prueba (half-open): si sale bien se cierra, si no se reabre."""

    def __init__(self, threshold: int = 3, cooldown: float = 30.0, clock: Callable[[], float] = time.monotonic) -> None:
        self.threshold, self.cooldown, self._clock = max(1, int(threshold)), float(cooldown), clock
        self._fails: dict[str, int] = {}
        self._open_until: dict[str, float] = {}

    def allow(self, endpoint: str) -> bool:
        until = self._open_until.get(endpoint)
        if until is None:
            return True
        if self._clock() >= until:
            self._open_until[endpoint] = self._clock() + self.cooldown        # half-open: solo una prueba por ventana
            return True
        return False

    def success(self, endpoint: str) -> None:
        self._fails.pop(endpoint, None)
        self._open_until.pop(endpoint, None)

    def failure(self, endpoint: str, *, immediate: bool = False) -> None:
        n = self._fails.get(endpoint, 0) + 1
        self._fails[endpoint] = n
        if immediate or n >= self.threshold:
            self._open_until[endpoint] = self._clock() + self.cooldown

    def is_open(self, endpoint: str) -> bool:
        until = self._open_until.get(endpoint)
        return until is not None and self._clock() < until


class Budget:
    """Presupuesto COMPARTIDO por todas las capas de una misma operación lógica."""

    def __init__(self, deadline_s: float, max_attempts: int, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self.deadline = clock() + float(deadline_s)
        self.attempts_left = max(1, int(max_attempts))

    def remaining(self) -> float:
        return self.deadline - self._clock()

    def take(self) -> None:
        if self.attempts_left <= 0:
            raise RetryExhausted("sin intentos en el presupuesto compartido")
        if self.remaining() <= 0:
            raise RetryExhausted("deadline global agotado")
        self.attempts_left -= 1


def parse_retry_after(value: str | None, now: float | None = None) -> float | None:
    """Retry-After en segundos o fecha HTTP → segundos (>= 0). Inválido o negativo ⇒ None."""
    v = (value or "").strip()
    if not v:
        return None
    if v.isascii() and v.isdigit():
        return float(int(v))
    try:
        when = parsedate_to_datetime(v).timestamp()
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    return max(0.0, when - (time.time() if now is None else now))


def classify(exc: BaseException) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        if code == 401:
            return "auth"
        if code == 429 or (code == 503 and exc.response.headers.get("retry-after")):
            return "rate_limit"
        return "fatal"
    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)):
        return "connect"
    if isinstance(exc, httpx.TimeoutException | asyncio.TimeoutError | TimeoutError):
        return "timeout"
    if isinstance(exc, (httpx.RemoteProtocolError, httpx.ReadError, httpx.WriteError)):
        return "disconnect"
    return "fatal"


def _retry_after_of(exc: BaseException) -> float | None:
    if isinstance(exc, httpx.HTTPStatusError):
        return parse_retry_after(exc.response.headers.get("retry-after"))
    return None


def next_delay(rule: Rule, attempt: int, retry_after: float | None, rng: random.Random | None = None) -> float:
    """Backoff exponencial con jitter completo, acotado por `cap`; Retry-After del servidor es un MÍNIMO."""
    r = rng or random.Random()  # nosec B311 — jitter, no criptografía
    jitter = r.uniform(0.0, min(rule.cap, rule.base * (2 ** max(0, attempt))))
    return max(jitter, retry_after) if retry_after is not None else jitter


async def run(op: Callable[[], Awaitable], *, budget: Budget, idempotent: bool, rules: dict[str, Rule] | None = None,
              sleep: Callable[[float], Awaitable] = asyncio.sleep, rng: random.Random | None = None,
              breaker: CircuitBreaker | None = None, endpoint: str = ""):
    """Ejecuta `op` con reintentos por clase gastando del `budget` compartido. `sleep` puede ser cancelable (si lanza, el backoff
    se interrumpe y la excepción sube). Con `breaker`+`endpoint`, un endpoint abierto falla rápido con `CircuitOpen`."""
    rules = rules or DEFAULT_RULES
    attempt = 0
    while True:
        if breaker is not None and not breaker.allow(endpoint):
            raise CircuitOpen(f"circuito abierto para «{endpoint}»: demasiados fallos o credenciales rechazadas; se reintentará más tarde")
        budget.take()
        try:
            res = await op()
            if breaker is not None:
                breaker.success(endpoint)
            return res
        except (RetryExhausted, AmbiguousEffect, CircuitOpen):
            raise                                              # una capa interior ya decidió: no se reintenta encima
        except Exception as exc:                               # noqa: BLE001 — se clasifica y se relanza si no procede
            cls = classify(exc)
            rule = rules.get(cls, DEFAULT_RULES["fatal"])
            if breaker is not None and cls in _BREAKER_CLASSES:
                breaker.failure(endpoint, immediate=(cls == "auth"))
            if not rule.retry:
                raise
            if rule.ambiguous and not idempotent:
                raise AmbiguousEffect(f"{cls}: el efecto pudo aplicarse; se reconcilia, no se repite") from exc
            if budget.attempts_left <= 0:
                raise RetryExhausted(f"sin intentos ({cls})") from exc
            delay = next_delay(rule, attempt, _retry_after_of(exc), rng)
            if delay >= budget.remaining():
                raise RetryExhausted(f"deadline global: la espera de {delay:.1f}s no cabe ({cls})") from exc
            attempt += 1
            await sleep(delay)
