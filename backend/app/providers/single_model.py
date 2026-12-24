"""single_model.py — Lite: un solo LLM cargado a la vez. Los modelos de embeddings NO cuentan como LLM.

  · `is_embedding(nombre)`: distingue modelos de embeddings (nomic-embed-text, bge-*, embeddinggemma, qwen3-embedding…).
  · `set_active(modelo)` / `get_active()`: el LLM «de la sesión»; las llamadas auxiliares (extractor de memoria, mejorar prompt…) usan ese.
  · `ensure(base, modelo)`: antes de cargar `modelo`, descarga de Ollama (keep_alive 0) cualquier OTRO LLM que `/api/ps` diga cargado.
  · `loaded(base)`: lo cargado ahora mismo, separado en `llms` y `embeddings`.

Apagable con ANDROMEDA_SINGLE_MODEL=0. NO VERIFICADO contra un Ollama real (solo con un servidor falso).
"""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import logging
import os
import time
import weakref

log = logging.getLogger("andromeda.single_model")

_EMBED_HINTS = ("embed", "bge-", "bge:", "e5-", "gte-", "minilm", "mxbai", "snowflake-arctic", "nomic-bert")
_active: str | None = None
_last_ok: dict[tuple[str, str], float] = {}      # AME-009: (endpoint, modelo) → instante de la última comprobación válida
_RECHECK_S = 15.0

# AME-009: estado conocido de cada (endpoint, modelo): desired (elegido, aún sin ver en /api/ps), loading (generación en curso tras
# pedirlo), resident (visto en /api/ps) o unknown (/api/ps no pudo responder: no se afirma ni «cargado» ni «descargado»).
STATES = ("desired", "loading", "resident", "unknown")
_states: dict[tuple[str, str], str] = {}


# B4: los fallos de `ensure` ya no son silenciosos. Si no se pudo garantizar un solo LLM puede haber dos cargados.
_fail_count = 0
_fail_last: dict | None = None


def _note_failure(donde: str, modelo: str | None, exc: BaseException | str) -> None:
    """Cuenta el fallo y deja una advertencia en el registro de diagnóstico (nunca lanza)."""
    global _fail_count, _fail_last
    motivo = f"{type(exc).__name__}: {exc}"[:300] if isinstance(exc, BaseException) else str(exc)[:300]
    _fail_count += 1
    _fail_last = {"ts": time.time(), "donde": donde, "modelo": modelo, "error": motivo}
    log.warning("single_model (%s): %s", donde, motivo)
    try:
        from app.observability import diagnostics
        diagnostics.log("modelos", f"no se pudo garantizar un solo LLM cargado ({donde})", detail=motivo, level="warn",
                        data={"donde": donde, "modelo": modelo, "fallos": _fail_count})
    except Exception:                                         # noqa: BLE001 — registrar nunca rompe el chat
        pass


def failure_stats() -> dict:
    return {"count": _fail_count, "last": dict(_fail_last) if _fail_last else None}


def reset_failures() -> None:
    global _fail_count, _fail_last
    _fail_count, _fail_last = 0, None


async def ensure_logged(base: str, model: str | None, *, donde: str = "chat") -> list[str]:
    """`ensure` para las rutas de chat: si falla, deja advertencia + contador y el chat sigue."""
    try:
        return await ensure(base, model)
    except Exception as exc:                                  # noqa: BLE001
        _note_failure(donde, model, exc)
        return []


def enabled() -> bool:
    return os.environ.get("ANDROMEDA_SINGLE_MODEL", "1").strip().lower() not in ("0", "false", "off", "no")


def is_embedding(name: str | None) -> bool:
    n = (name or "").lower()
    return any(h in n for h in _EMBED_HINTS)


def set_active(model: str | None) -> None:
    global _active
    if model and not is_embedding(model):
        _active = model


def get_active() -> str | None:
    return _active


def _same(a: str, b: str) -> bool:
    a, b = a.lower(), b.lower()
    return a == b or a == b + ":latest" or b == a + ":latest"


async def loaded(base: str) -> dict:
    """{'llms': [...], 'embeddings': [...], 'available': bool, 'status': int|None, 'reason': str} con lo que Ollama tiene en memoria.
    AME-009: `available=False` (error de red, no-200, JSON inválido) NO significa «nada cargado»: es «no se sabe»; las listas
    quedan vacías por compatibilidad, pero quien decida algo con ellas debe mirar `available`."""
    from app.providers import ollama_http
    out: dict = {"llms": [], "embeddings": [], "available": False, "status": None, "reason": ""}
    try:
        async with ollama_http.session() as c:
            r = await c.get(f"{base.rstrip('/')}/api/ps", timeout=ollama_http.timeouts(4.0))
            out["status"] = getattr(r, "status_code", None)
            if r.status_code != 200:
                out["reason"] = f"HTTP {r.status_code}"
                return out
            for m in (r.json().get("models") or []):
                name = m.get("name") or m.get("model") or ""
                if not name:
                    continue
                item = {"nombre": name, "tamano_gb": round((m.get("size") or 0) / 1e9, 2),
                        "en_vram_gb": round((m.get("size_vram") or 0) / 1e9, 2)}
                if not is_embedding(name):
                    try:                                   # M3a: se aprende lo que ocupa de verdad este modelo
                        from app.providers import memory_profile
                        memory_profile.observe(name, m.get("digest"), m.get("context_length"), m.get("size"))
                    except Exception:                      # noqa: BLE001
                        pass
                out["embeddings" if is_embedding(name) else "llms"].append(item)
            out["available"] = True
    except Exception as exc:                                  # noqa: BLE001
        out["llms"], out["embeddings"] = [], []
        out["reason"] = f"{type(exc).__name__}: {exc}"[:200]
        log.debug("loaded: %s", exc)
    return out


def model_state(base: str, model: str) -> str:
    """Último estado conocido de `model` en el endpoint (`unknown` si nunca se ha observado)."""
    return _states.get((_endpoint(base), (model or "").lower()), "unknown")


def _set_state(base: str, model: str | None, state: str) -> None:
    if model:
        _states[(_endpoint(base), model.lower())] = state


VERIFY_TRIES, VERIFY_WAIT_S = 3, 0.25


async def _residency(base: str, name: str) -> str:
    """'resident' | 'absent' | 'unknown' tras pedir keep_alive=0 (con pequeño reintento). 'unknown' = /api/ps no respondió:
    no se puede afirmar que se descargó (AME-009: antes se leía como «descargado»)."""
    import asyncio
    estado = "unknown"
    for i in range(VERIFY_TRIES):
        cur = await loaded(base)
        if not cur.get("available", True):
            estado = "unknown"
        elif any(_same(m["nombre"], name) for m in cur["llms"]):
            estado = "resident"
        else:
            return "absent"
        if i < VERIFY_TRIES - 1:
            await asyncio.sleep(VERIFY_WAIT_S)
    return estado


async def _still_loaded(base: str, name: str) -> bool:
    """¿Sigue `name` en /api/ps tras pedir keep_alive=0? Solo `absent` cuenta como descargado; `unknown` se trata como «sigue»
    (no se puede refutar) para que el llamador lo señale como fallo en vez de darlo por bueno."""
    return await _residency(base, name) != "absent"


# AUD-007 (decisión de Pau): un solo LLM activo. Toda GENERACIÓN y todo cambio de modelo de un endpoint pasan por un candado
# async por (bucle, endpoint): nada se descarga mientras algo lo usa y nunca hay dos LLM distintos generando a la vez.
# Los subagentes comparten el LLM activo (usan el `chat` del padre), así que se serializan aquí. No es reentrante: no
# se debe pedir otro `generation_slot`/`ensure` desde dentro de uno.
_gen_locks: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, asyncio.Lock]]" = weakref.WeakKeyDictionary()


# AME-008: un solo dueño del candado de endpoint. `generation_slot` marca en este contexto los endpoints que ya posee; `ensure`,
# `ensure_logged` y un `generation_slot` anidado sobre un endpoint ya poseído NO vuelven a pedir el candado (no es reentrante: antes
# era un deadlock), reutilizan el turno del dueño.
_HELD: contextvars.ContextVar[frozenset] = contextvars.ContextVar("andromeda_gen_held", default=frozenset())


def _yo() -> tuple:
    """Identidad del dueño: la tarea actual. Una tarea hija hereda el contexto pero NO el turno (no puede saltarse la cola)."""
    try:
        return (id(asyncio.current_task()),)
    except RuntimeError:
        return (0,)


def _poseo(ep: str) -> bool:
    return (ep, _yo()) in _HELD.get()


def holds(base: str) -> bool:
    return _poseo(_endpoint(base))


def _endpoint(base: str) -> str:
    return (base or "").strip().rstrip("/").lower()


def _gen_lock(base: str) -> asyncio.Lock:
    per_loop = _gen_locks.setdefault(asyncio.get_running_loop(), {})
    return per_loop.setdefault(_endpoint(base), asyncio.Lock())


_leases: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, tuple[str, asyncio.Semaphore]]]" = weakref.WeakKeyDictionary()


def _lease(base: str):
    try:
        return _leases.get(asyncio.get_running_loop(), {}).get(_endpoint(base))
    except RuntimeError:
        return None


@contextlib.asynccontextmanager
async def shared_model(base: str, model: str, parallel: int):
    """BANCO-RAPIDO-CLASES: varias generaciones CONCURRENTES del MISMO modelo ya cargado (casos independientes del banco), sin romper
    «un solo LLM»: toma el candado del endpoint una vez (nada más puede cambiar de modelo mientras dure), deja cargado solo `model` y,
    dentro, `generation_slot(base, model)` usa un semáforo de `parallel` plazas en vez del candado. Otro modelo espera a que termine."""
    if not enabled() or parallel <= 1 or not model:
        yield
        return
    async with _gen_lock(base):
        await _ensure_locked(base, model)
        per_loop = _leases.setdefault(asyncio.get_running_loop(), {})
        per_loop[_endpoint(base)] = (model, asyncio.Semaphore(int(parallel)))
        try:
            yield
        finally:
            per_loop.pop(_endpoint(base), None)


# R10 (4-dic): prioridad al interactivo. Las generaciones de FONDO (consolidación de memoria…) se marcan con `background()`; una de fondo no se pone en cola
# del candado (sondea hasta que está libre y nadie interactivo espera): las interactivas siempre pasan antes. No hay preempción: lo que ya está generando termina (cancelarlo a mitad exige validarlo con un Ollama real).
_BG: contextvars.ContextVar[bool] = contextvars.ContextVar("andromeda_bg_generation", default=False)
_interactive_waiting: dict[str, int] = {}
BG_POLL_S = 0.05


@contextlib.contextmanager
def background():
    """Las generaciones que ocurran dentro son de fondo (ceden ante las interactivas que esperan)."""
    tok = _BG.set(True)
    try:
        yield
    finally:
        _BG.reset(tok)


def generation_busy(base: str, model: str) -> bool:
    """Consulta en el mismo bucle, justo antes de entrar en generation_slot."""
    if not enabled() or _poseo(_endpoint(base)):
        return False
    lease = _lease(base)
    if lease is not None and _same(lease[0], model):
        return lease[1].locked()
    return _gen_lock(base).locked()


@contextlib.asynccontextmanager
async def generation_slot(base: str, model: str | None = None):
    """Turno de generación del endpoint: espera a que acabe lo que lo usa, deja cargado solo `model` y lo retiene mientras dura el `with`.
    Con ANDROMEDA_SINGLE_MODEL=0 no serializa (el usuario sale de Lite)."""
    if not enabled():
        yield
        return
    lease = _lease(base)
    if lease is not None and model and _same(lease[0], model):     # mismo modelo dentro de `shared_model`: concurrencia acotada
        async with lease[1]:
            yield
        return
    ep = _endpoint(base)
    if _poseo(ep):                                                 # AME-008: ya somos el dueño del turno de este endpoint
        yield
        return
    if _BG.get():
        lock = _gen_lock(base)
        while _interactive_waiting.get(ep, 0) > 0 or lock.locked():      # R10: el fondo NO hace cola: espera a que no haya nadie delante
            await asyncio.sleep(BG_POLL_S)
        async with _gen_lock(base):
            tok = _HELD.set(_HELD.get() | {(ep, _yo())})
            try:
                await _ensure_locked(base, model)
                yield
            finally:
                _HELD.reset(tok)
        return
    _interactive_waiting[ep] = _interactive_waiting.get(ep, 0) + 1
    try:
        await _gen_lock(base).acquire()
    finally:
        _interactive_waiting[ep] = max(0, _interactive_waiting.get(ep, 1) - 1)
    tok = _HELD.set(_HELD.get() | {(ep, _yo())})
    try:
        await _ensure_locked(base, model)
        _set_state(base, model, "loading")
        yield
    finally:
        _HELD.reset(tok)
        _gen_lock(base).release()


async def activate(base: str, model: str, *, force: bool = True) -> dict:
    """El ORQUESTADOR elige el LLM activo (puede cambiarlo entre pasos): espera a lo que use el actual, lo descarga y carga el nuevo."""
    if not model or is_embedding(model):
        return {"activo": get_active(), "descargados": [], "cambiado": False}
    previo = get_active()
    descargados = await ensure(base, model, force=force)
    return {"activo": get_active(), "descargados": descargados, "cambiado": previo != get_active()}


async def ensure(base: str, model: str | None, *, force: bool = False) -> list[str]:
    """Deja cargado como mucho UN LLM (`model`). Devuelve los que descargó. Nunca lanza.
    Espera antes a cualquier generación en curso del endpoint (AUD-007)."""
    if not enabled() or not model or is_embedding(model):
        return []
    lease = _lease(base)
    if lease is not None and _same(lease[0], model):      # ya cargado y retenido por `shared_model`
        return []
    if holds(base):                                       # AME-008: dentro de un `generation_slot` propio: sin candado doble
        return await _ensure_locked(base, model, force=force)
    async with _gen_lock(base):
        return await _ensure_locked(base, model, force=force)


async def _ensure_locked(base: str, model: str | None, *, force: bool = False) -> list[str]:
    """Cuerpo de `ensure`; el llamador ya tiene el candado del endpoint."""
    if not enabled() or not model or is_embedding(model):
        return []
    set_active(model)
    now = time.monotonic()
    ep = _endpoint(base)
    for k in [k for k in _last_ok if k[0] == ep and k[1] != model]:      # AUD-007: cambiar de modelo invalida la caché del anterior (A→B→A recarga)
        _last_ok.pop(k, None)
    if not force and now - _last_ok.get((ep, model), 0.0) < _RECHECK_S:
        return []
    _set_state(base, model, "desired")
    unloaded: list[str] = []
    try:
        from app.providers import ollama_http
        cur = await loaded(base)
        if not cur.get("available", True):                      # AME-009: /api/ps no respondió: no se sabe qué hay cargado
            _set_state(base, model, "unknown")
            _note_failure("observacion", model, f"/api/ps no disponible ({cur.get('reason') or cur.get('status')})")
            return []                                           # sin caché: la próxima llamada vuelve a mirar
        if any(_same(m["nombre"], model) for m in cur["llms"]):
            _set_state(base, model, "resident")
        for m in cur["llms"]:
            if _same(m["nombre"], model):
                continue
            try:
                async with ollama_http.session() as c:
                    resp = await c.post(f"{base.rstrip('/')}/api/generate", json={"model": m["nombre"], "keep_alive": 0},
                                        timeout=ollama_http.timeouts(20.0))
                if int(getattr(resp, "status_code", 200) or 200) >= 400:        # V2-INF-01: un 4xx/5xx NO es «descargado»
                    raise RuntimeError(f"HTTP {resp.status_code} al descargar")
                if await _still_loaded(base, m["nombre"]):                       # V2-INF-01: descarga VERIFICADA con /api/ps
                    raise RuntimeError("sigue residente (o /api/ps sin respuesta) tras keep_alive=0")
                unloaded.append(m["nombre"])
            except Exception as exc:                          # noqa: BLE001
                _note_failure("descarga", m["nombre"], exc)         # queda cargado el otro LLM: se avisa
        _last_ok[(ep, model)] = now
        if unloaded:
            try:
                from app.observability import diagnostics
                diagnostics.log("modelos", f"Lite: descargados {unloaded} (solo queda {model})",
                                data={"descargados": unloaded, "activo": model}, level="info")   # es el comportamiento esperado de «una IA cada vez»
            except Exception:                                 # noqa: BLE001
                pass
    except Exception as exc:                                  # noqa: BLE001
        _note_failure("ensure", model, exc)
    return unloaded


async def unload(base: str, name: str) -> None:
    """Descarga un modelo de Ollama. Mejor esfuerzo: si falla, el turno sigue."""
    try:
        from app.security.netpolicy import guarded_client
        async with guarded_client("model_unload", timeout=10.0, trust_env=False) as c:
            await c.post(base.rstrip("/") + "/api/generate", json={"model": name, "keep_alive": 0})
    except Exception:                                           # noqa: BLE001
        log.debug("no se pudo descargar %s", name, exc_info=True)
