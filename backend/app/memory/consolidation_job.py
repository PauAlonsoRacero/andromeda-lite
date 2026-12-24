"""memory/consolidation_job.py — consolidación de la memoria EN REPOSO (P15 §4; V2-MEM-01).

Cada minuto: si el store es elegible (existe, no degradado, sin generación en curso desde hace ≥ 3 min y fuera de su ventana
de 6 h / backoff) consolida. Solo entonces, y con «extracción con modelo pequeño» activada, se sondea Ollama (URL configurada
del store) y se usa el extractor v2 con esquema; si no, solo reglas (duplicados exactos y caducidad de episodios). Nunca
descarga modelos ni carga uno grande (§11.8).

Estado POR STORE (`status()`): intentos, último éxito, fallos seguidos, próximo reintento (backoff exponencial, tope 6 h) y
el último error SANEADO (clase + código HTTP; nunca el mensaje, que puede llevar contenido del usuario). Un fallo no marca
éxito: reintenta con backoff en vez de esperar 6 h.

NEW-11 (revisión periódica ligera): el disparador es «hay trabajo pendiente». Si la memoria no cambió desde la última pasada
buena (huella del registro + recuento de vivos) no se sondea ni se llama al modelo. Una sola pasada a la vez (cesión del
presupuesto de fondo `memory_review`, también cede ante lo interactivo). Lo que propone el modelo queda como PROPUESTA en
`memory/review.py` (no se aplica sin aprobación). Frecuencia y suspensión en la configuración de la revisión; el bucle usa
`core/periodic.run_every` (medido y pausado en reposo prolongado) en vez de un bucle propio.
"""
from __future__ import annotations

import asyncio
import logging
import time

from app.observability import activity

logger = logging.getLogger("andromeda.memory.consolidation")
IDLE_S = 180
EVERY_S = 6 * 3600
BACKOFF_BASE_S = 300
TIMEOUT_S = 600
MANUAL_COOLDOWN_S = 300                       # PMN-002: cuota entre «Revisar ahora» (no es un temporizador: solo limita el botón)
_AUTO = object()
_estado: dict[str, dict] = {}                 # clave de store → attempts/failures/last_attempt/last_success/next_retry/last_error
_manual: dict[str, dict] = {}                 # clave de store → {"last": instante de la última revisión manual, "task": tarea en curso}


def _clave(store) -> str:
    return str(getattr(store, "db_path", None) or id(store))


def status() -> dict[str, dict]:
    return {k: dict(v) for k, v in _estado.items()}


def _sanea(exc: BaseException) -> str:
    code = getattr(exc, "status", None) or getattr(getattr(exc, "response", None), "status_code", None)
    return type(exc).__name__ + (f" HTTP {code}" if isinstance(code, int) else "")


def _fallo(st: dict, t: float, motivo: str) -> None:
    st["failures"] += 1
    st["last_error"] = motivo
    st["next_retry"] = t + min(EVERY_S, BACKOFF_BASE_S * 2 ** (st["failures"] - 1))


def _huella(store) -> str:
    """Cambia con cualquier escritura propia de la memoria (registro) o altas/bajas; no con lecturas ni contadores de uso."""
    try:
        with store._lock:
            c = store._db()
            log = c.execute("SELECT COALESCE(MAX(id), 0) FROM memory_log").fetchone()[0]
            vivos = c.execute("SELECT COUNT(*), COALESCE(MAX(created_at), '') FROM memories WHERE valid_until IS NULL OR "
                              "valid_until=''").fetchone()
        return f"{log}:{vivos[0]}:{vivos[1]}"
    except Exception:                                   # noqa: BLE001 — sin huella: se trabaja (no se supone «sin cambios»)
        return ""


def _data_dir():
    from app.platform_support import paths
    return paths.data_dir()


def _nuevo_estado() -> dict:
    return {"attempts": 0, "failures": 0, "last_attempt": 0.0, "last_success": 0, "next_retry": 0.0, "last_error": "", "unchanged": 0,
            "last_fp": "", "proposals": 0, "last_skip": "", "last_result": None}


def _skip(store, motivo: str) -> None:
    _estado.setdefault(_clave(store), _nuevo_estado())["last_skip"] = motivo


def _resumen(res: dict) -> dict:
    """PMN-002: qué se revisó, separando lo determinista (se aplica y es deshacible desde el registro) de lo que decide el modelo
    (solo propuestas que requieren aceptación). Solo contadores: nunca contenido de la memoria."""
    return {"deterministic": {"duplicados": int(res.get("duplicados", 0)), "caducados": int(res.get("caducados", 0))},
            "model": {"propuestas": int(res.get("propuestas", 0)), "contradicciones": int(res.get("contradicciones", 0)),
                      "obsoletos": int(res.get("obsoletos", 0)), "modelo_error": str(res.get("modelo_error", ""))}}


def describe(store, *, now: float | None = None) -> dict:
    """PMN-002: estado explicable de la revisión diferida de `store`: qué estado, por qué, cuándo es la próxima elegibilidad,
    qué se revisó la última vez y cuántas propuestas esperan. Solo lectura: no sondea el modelo ni toca la memoria."""
    t = now if now is not None else time.time()
    if store is None or getattr(store, "degraded", False):
        return {"state": "unavailable", "reason": "store_missing" if store is None else "store_degraded", "next_eligible": None,
                "last_success": 0, "last_error": "", "last_result": None, "pending_proposals": 0}
    from app.memory import review as rv
    k = _clave(store)
    st = _estado.get(k) or _nuevo_estado()
    cfg = rv.load_config(_data_dir())
    pend = len(rv.ReviewStore(_data_dir()).list(status="proposed"))
    manual = _manual.get(k) or {}
    tarea = manual.get("task")
    base = {"next_eligible": None, "last_success": st["last_success"], "last_error": st["last_error"], "last_result": st["last_result"],
            "pending_proposals": pend, "every_h": cfg["every_h"], "attempts": st["attempts"], "unchanged_checks": st["unchanged"]}
    if tarea is not None and not tarea.done():
        return {**base, "state": "running", "reason": "running"}
    if not cfg["enabled"]:
        return {**base, "state": "paused", "reason": "paused_by_user"}
    if t < st["next_retry"]:
        retry = float(st["next_retry"])
        if st["failures"]:
            return {**base, "state": "backoff", "reason": "recent_failure", "next_eligible": retry}
        if st["last_fp"] and st["unchanged"] >= 0 and st["last_success"]:
            return {**base, "state": "unchanged", "reason": "no_changes", "next_eligible": retry}
        return {**base, "state": "waiting_window", "reason": "scheduled", "next_eligible": retry}
    if activity.idle_seconds() < IDLE_S:
        return {**base, "state": "waiting_idle", "reason": "interactive_use", "idle_needed_s": IDLE_S}
    from app.core.power_policy import POLICY                     # PMN-025: «en pausa por batería/suspensión» visible
    energia = POLICY.background_blocked("memory_review")
    if energia:
        return {**base, "state": "paused_power", "reason": energia}
    if st["last_fp"] and _huella(store) == st["last_fp"]:
        return {**base, "state": "unchanged", "reason": "no_changes"}
    return {**base, "state": "ready", "reason": "ready"}


def cancel_run(store) -> bool:
    """PMN-002: cancela la revisión manual en curso de `store` (libera el permiso de fondo). False si no hay ninguna."""
    tarea = (_manual.get(_clave(store)) or {}).get("task")
    if tarea is None or tarea.done():
        return False
    tarea.cancel()
    return True


async def run_now(app, *, now: float | None = None, model_fn=_AUTO, use_model: bool = True, store=None) -> dict:
    """PMN-002: «Revisar ahora». Reutiliza `tick` con las MISMAS restricciones de memoria (sin cambios no sondea ni llama al modelo,
    una pasada a la vez, cede ante lo interactivo, propuestas idempotentes); solo se salta la espera de inactividad y la ventana de
    frecuencia, porque la pide la persona. Cuota: una cada MANUAL_COOLDOWN_S. `use_model=False` = solo reglas deterministas.
    Devuelve {status: done|unchanged|busy|cooldown|cancelled|failed|unavailable, ...}."""
    t = now if now is not None else time.time()
    store = store if store is not None else getattr(getattr(app, "state", None), "memory_store", None)
    if store is None or getattr(store, "degraded", False):
        return {"status": "unavailable"}
    k = _clave(store)
    man = _manual.setdefault(k, {"last": 0.0, "task": None})
    if man["task"] is not None and not man["task"].done():
        return {"status": "busy", "reason": "already_running"}
    if t < man["last"] + MANUAL_COOLDOWN_S and man["last"]:
        return {"status": "cooldown", "retry_after_s": int(man["last"] + MANUAL_COOLDOWN_S - t) + 1}
    st = _estado.setdefault(k, _nuevo_estado())
    st["last_skip"] = ""
    if not use_model:
        model_fn = None
    man["task"] = asyncio.current_task()
    try:
        res = await tick(app, now=t, model_fn=model_fn, store=store, force=True)
    except asyncio.CancelledError:
        man["last"] = t
        return {"status": "cancelled"}
    finally:
        man["task"] = None
    man["last"] = t
    if res is None:
        motivo = st["last_skip"] or "unknown"
        return {"status": {"unchanged": "unchanged", "busy": "busy", "failed": "failed"}.get(motivo, "busy" if motivo == "interactive" else motivo),
                "reason": motivo}
    return {"status": "done", "result": _resumen(res)}


async def tick(app, *, now: float | None = None, model_fn=_AUTO, store=None, force: bool = False) -> dict | None:
    """Un intento de consolidar `store` (por defecto el de la app). `model_fn=None` fuerza solo reglas; sin indicar, se sondea
    el modelo pequeño DESPUÉS de comprobar la elegibilidad. `force=True` (revisión manual, PMN-002): sin espera de inactividad, de
    pausa automática ni de ventana; sigue exigiendo almacén sano, presupuesto de fondo libre y memoria con cambios."""
    t = now if now is not None else time.time()
    store = store if store is not None else getattr(getattr(app, "state", None), "memory_store", None)
    if store is None or getattr(store, "degraded", False):
        return None
    if not force and activity.idle_seconds() < IDLE_S:
        _skip(store, "interactive")
        return None
    from app.memory import review as rv
    cfg = rv.load_config(_data_dir())
    if not cfg["enabled"] and not force:                # suspendida por la persona
        _skip(store, "paused")
        return None
    st = _estado.setdefault(_clave(store), _nuevo_estado())
    for k, v in _nuevo_estado().items():
        st.setdefault(k, v)
    if t < st["next_retry"] and not force:
        _skip(store, "scheduled")
        return None
    cada = int(cfg["every_h"]) * 3600
    huella = _huella(store)
    if huella and huella == st["last_fp"]:              # sin trabajo pendiente: ni sondeo ni modelo
        st["unchanged"] += 1
        st["next_retry"] = t + cada
        _skip(store, "unchanged")
        return None
    from app.core.resource_budget import BUDGET
    lease = BUDGET.try_background("memory_review", user_initiated=force)   # otro disparador ya trabaja o hay algo interactivo: no duplicar
    if lease is None:
        razon = BUDGET.background_blocked("memory_review")                  # PMN-025: batería/suspensión/reanudando se ven, no son «busy»
        _skip(store, razon if razon in ("suspendido", "bateria", "bateria_baja", "reanudando") else "busy")
        return None
    try:
        st["attempts"] += 1
        st["last_attempt"] = t
        from app.memory.blocks import consolidate
        try:
            if model_fn is _AUTO:
                model_fn = await _modelo_pequeno(app, store)
            res = await asyncio.wait_for(consolidate(store, model=model_fn, propose=True), TIMEOUT_S)
        except asyncio.CancelledError:
            raise
        except Exception as exc:                        # noqa: BLE001 — un trabajo de fondo nunca tumba la app
            _fallo(st, t, _sanea(exc))
            logger.warning("consolidación en reposo falló (%s); reintento en %ds", st["last_error"], int(st["next_retry"] - t))
            _skip(store, "failed")
            return None
        items = res.pop("propuestas_items", None) or []
        if items:
            nuevas = rv.ReviewStore(_data_dir()).add_many(items, store_key=_clave(store))
            st["proposals"] += len(nuevas)
        if res.get("modelo_error"):                     # reglas aplicadas, modelo falló: reintentar con backoff
            _fallo(st, t, res["modelo_error"])
            st["last_result"] = _resumen({**res, "propuestas": len(items)})
            logger.warning("consolidación con modelo falló (%s); reintento en %ds", st["last_error"], int(st["next_retry"] - t))
            return res
        st.update(failures=0, last_error="", last_success=t, next_retry=t + cada, last_fp=_huella(store), last_skip="",
                  last_result=_resumen({**res, "propuestas": len(items)}))
        logger.info("memoria consolidada en reposo: %s", res)
        return res
    finally:
        lease.release()


async def _modelo_pequeno(app, store=None):
    """ChatFn con el modelo pequeño instalado, o None (solo si el usuario activó la extracción con modelo)."""
    try:
        from app.config import settings
        from app.platform_support.flags import get_flag
        if not get_flag(settings, "andromeda_mem_llm_extract"):
            return None
        from app.memory.llm_extractor import pick_small_model
        from app.ollama_resolver import ollama_url
        from app.providers.gateway import list_local_models, provider_for
        store = store if store is not None else getattr(getattr(app, "state", None), "memory_store", None)
        url = (getattr(store, "ollama_url", "") or ollama_url(settings)).rstrip("/")
        m = pick_small_model(await list_local_models(url))
        if not m:
            return None

        async def chat(msgs, opts):
            from app.providers import single_model
            prov, nombre = provider_for(m, url)
            with single_model.background():                  # R10: cede el candado a los turnos del usuario que esperan
                return await prov.chat(nombre, msgs, options={"temperature": 0, "num_ctx": 4096}, format=opts.get("format"))
        return chat
    except Exception:                                   # noqa: BLE001
        logger.debug("sin modelo pequeño para consolidar", exc_info=True)
        return None


async def loop(app) -> None:
    """Una comprobación por minuto, barata (la elegibilidad y la huella se miran ANTES de cualquier inferencia)."""
    from app.core.periodic import run_every
    await run_every("revision_memoria", 60, lambda: tick(app), pause_when_idle_s=0)
