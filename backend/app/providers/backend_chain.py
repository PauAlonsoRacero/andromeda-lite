"""core/backend_chain.py — cadena de respaldo ordenada con enfriamiento (AD4 BE-01) y puerta de funciones por capacidad.

La cadena NO toca permisos, rutas de datos ni herramientas: pasa `messages` y `opts` tal cual a cada backend y devuelve su respuesta.
Un fallo de conexión/tiempo/429/5xx pone ese backend en enfriamiento (`cooldown_s`) y se prueba el siguiente; un error de petición
(4xx, desbordamiento de contexto) se propaga porque otro backend fallaría igual. Si el backend ya había emitido texto por streaming,
NO se reintenta en otro (duplicaría texto en pantalla y el efecto es ambiguo). El estado (enfriamientos, último cambio) es público
para que la interfaz muestre quién respondió. Experimental: `maybe_wrap` solo actúa con ANDROMEDA_BACKEND_CHAIN=1.
"""
from __future__ import annotations

import os
import threading
import time
from collections.abc import Awaitable, Callable

import httpx

from app.providers import backend_caps, backend_profiles
from app.providers.backend_iface import BackendError

ChatFn = Callable[[list[dict], dict], Awaitable]
_LOCK = threading.Lock()
_STATE: dict[str, dict] = {}              # id → {"until": monotonic, "failures": int, "last_error": str}
_LAST_SWITCH: dict = {}


class AllBackendsFailed(Exception):
    def __init__(self, errors: dict[str, str]):
        super().__init__("; ".join(f"{k}: {v}" for k, v in errors.items()) or "sin backends")
        self.errors = errors


def enabled() -> bool:
    return os.environ.get("ANDROMEDA_BACKEND_CHAIN", "0").strip().lower() in ("1", "true", "yes", "on")


def is_backend_failure(exc: BaseException) -> bool:
    """¿Falla del backend (probar otro) o de la petición (propagar)?"""
    if isinstance(exc, BackendError):
        return exc.kind in ("connect", "timeout") or (exc.kind == "http" and (exc.status or 0) >= 500) or exc.status == 429
    if isinstance(exc, httpx.HTTPStatusError):
        s = exc.response.status_code
        return s >= 500 or s == 429
    return isinstance(exc, (httpx.TransportError, ConnectionError, TimeoutError, OSError))


def reset() -> None:
    with _LOCK:
        _STATE.clear()
        _LAST_SWITCH.clear()


class BackendChain:
    def __init__(self, entries: list[tuple[str, ChatFn]], *, cooldown_s: float = 60.0, clock: Callable[[], float] = time.monotonic):
        if not entries:
            raise ValueError("cadena vacía")
        self.entries, self.cooldown_s, self.clock = entries, cooldown_s, clock

    def _cooling(self, bid: str) -> bool:
        with _LOCK:
            return _STATE.get(bid, {}).get("until", 0.0) > self.clock()

    async def chat(self, messages: list[dict], opts: dict) -> object:
        order = [e for e in self.entries if not self._cooling(e[0])] or list(self.entries)    # todo en enfriamiento: se intenta igual
        errors: dict[str, str] = {}
        emitted = [0]
        user_delta = opts.get("on_delta")
        call_opts = dict(opts)
        if callable(user_delta):
            def _count(t):
                emitted[0] += 1
                user_delta(t)
            call_opts["on_delta"] = _count
        for i, (bid, fn) in enumerate(order):
            emitted[0] = 0
            try:
                reply = await fn(messages, dict(call_opts))
            except Exception as exc:                     # noqa: BLE001
                if not is_backend_failure(exc):
                    raise
                with _LOCK:
                    st = _STATE.setdefault(bid, {"failures": 0})
                    st.update(until=self.clock() + self.cooldown_s, failures=st["failures"] + 1,
                              last_error=f"{type(exc).__name__}: {str(exc)[:120]}")
                errors[bid] = st["last_error"]
                if emitted[0] > 0:
                    raise                                # ya salió texto: no se repite en otro backend
                continue
            with _LOCK:
                _STATE[bid] = {"failures": 0, "until": 0.0, "last_error": ""}
                if i > 0 or errors:
                    _LAST_SWITCH.update(to=bid, **{"from": next(iter(errors), order[0][0])}, reason=next(iter(errors.values()), ""),
                                        at=backend_caps.now_iso())
                else:
                    _LAST_SWITCH.clear()
            u = getattr(reply, "usage", None)
            if isinstance(u, dict):
                u["backend_id"] = bid                   # solo etiqueta de observabilidad
            return reply
        raise AllBackendsFailed(errors)

    def status(self) -> dict:
        now = self.clock()
        with _LOCK:
            ents = [{"id": bid, "state": "cooldown" if _STATE.get(bid, {}).get("until", 0.0) > now else "ok",
                     "cooldown_left_s": max(0, round(_STATE.get(bid, {}).get("until", 0.0) - now)),
                     "failures": _STATE.get(bid, {}).get("failures", 0), "last_error": _STATE.get(bid, {}).get("last_error", "")}
                    for bid, _ in self.entries]
            return {"entries": ents, "last_switch": dict(_LAST_SWITCH) or None}


def build_chain(primary_chat: ChatFn, model: str, *, cooldown_s: float = 60.0) -> BackendChain:
    """Ollama (primario recibido) + los backends del orden configurado que estén activos Y sondeados para este modelo."""
    from app.providers import backend_iface
    profs = backend_profiles.load_all()
    entries: list[tuple[str, ChatFn]] = [("ollama", primary_chat)]
    for bid in backend_profiles.get_chain_order():
        p = profs.get(bid)
        if p is None or bid == "ollama":
            continue
        ok, _why = backend_profiles.is_active(p, model)
        if ok:
            entries.append((bid, backend_iface.build(p).make_chat(backend_profiles.backend_model(p, model))))
    return BackendChain(entries, cooldown_s=cooldown_s)


def maybe_wrap(primary_chat: ChatFn, model: str) -> ChatFn:
    """Experimental, apagado por defecto. Sin backends de respaldo activos devuelve `primary_chat` intacto."""
    if not enabled():
        return primary_chat
    try:
        ch = build_chain(primary_chat, model)
    except Exception:                                    # noqa: BLE001 — nunca romper el camino por defecto
        return primary_chat
    return primary_chat if len(ch.entries) < 2 else ch.chat


def feature_gate(backend_id: str, model: str, requires: list[str]) -> dict:
    """Un modelo sin una capacidad requerida desactiva SOLO esa función, con motivo (no el backend entero)."""
    disabled = []
    for cap in requires:
        c = backend_caps.get_capability(backend_id, model, cap)
        if not c["available"]:
            disabled.append({"capability": cap, "reason": c["reason"] or "sin sonda"})
    return {"ok": not disabled, "disabled": disabled}
