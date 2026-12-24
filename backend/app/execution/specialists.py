"""
executor.py — Motor de ejecución de especialistas de Andromeda.

Lanza las llamadas a Ollama en paralelo usando asyncio.gather().

Por qué asyncio y no threads:
  - Las llamadas a Ollama son I/O-bound (esperar respuesta de GPU/CPU)
  - asyncio.gather() lanza N coroutines simultáneamente en el mismo event loop
  - Con threads, el GIL de Python limita el paralelismo real en I/O
  - httpx.AsyncClient es el cliente HTTP async estándar en 2025

Modos de ejecución:
  - PARALELO (default): todos los especialistas se lanzan a la vez
    Latencia = max(latencia_spec1, latencia_spec2, ...) — no suma
  - SERIE (strategy="chain"): el output de cada especialista
    se pasa como contexto al siguiente — latencia suma

Uso:
    results = await execute_specialists(
        specialists=[sw_eng_profile, verifier_profile],
        prompt="Fix this bug...",
        strategy="iterative_refine",
        config={"temperature": 0.7, "max_tokens": 2048, "timeout": 120},
    )
    # results = [{specialist_id, content, latency_ms, success, ...}, ...]
"""

import asyncio
import logging
import time

import httpx
from app.providers import ollama_wire
from app.ollama_resolver import ollama_url as _ollama_url

from app.models.schemas import SpecialistProfile
from app.specialists.identity import with_identity

logger = logging.getLogger("andromeda.executor")

try:
    from app.observability import diagnostics as diag
except Exception:                                        # pragma: no cover
    class _Nulo:                                         # el registro nunca es obligatorio
        @staticmethod
        def log(*a, **k): pass
        @staticmethod
        def is_enabled(): return False
    diag = _Nulo()



def _tuned_options(base: dict, config: dict | None) -> dict:
    """Añade a las opciones los parámetros ajustados al hardware detectado."""
    try:
        from app.providers.inference_tuning import options_from_hardware
        return options_from_hardware(base, (config or {}).get("hardware"))
    except Exception:
        return base          # ante cualquier duda, los valores de siempre



def _keep_alive() -> str:
    """Cuánto tiempo mantiene Ollama el modelo en memoria tras responder.

    Configurable con ANDROMEDA_KEEP_ALIVE (formato de Ollama: "30m", "1h",
    "-1" para indefinido, "0" para descargar al terminar). Por defecto 30
    minutos: suficiente para una sesión de trabajo sin retener VRAM toda la
    noche.
    """
    import os
    return (os.environ.get("ANDROMEDA_KEEP_ALIVE") or "30m").strip()



async def execute_specialists(
    specialists: list[SpecialistProfile],
    prompt: str,
    strategy: str,
    config: dict,
) -> list[dict]:
    """
    Ejecuta los especialistas y retorna sus respuestas.

    Args:
        specialists: Lista de especialistas a ejecutar
        prompt: Texto del usuario
        strategy: Estrategia de ejecución (determina si paralelo o serie)
        config: Configuración de inferencia:
                  - ollama_url: URL base de Ollama
                  - temperature: temperatura de generación
                  - max_tokens: tokens máximos
                  - timeout: timeout en segundos

    Returns:
        Lista de dicts con el resultado de cada especialista.
        Cada resultado:
          {specialist_id, model_name, content, latency_ms, success, error}
        Un especialista que falla tiene success=False y content="".
        NUNCA lanza excepción — los errores individuales se capturan.
    """
    if not specialists:
        logger.warning("execute_specialists llamado sin especialistas. Retornando vacío.")
        return []

    # Lite: una IA cada vez. Un solo especialista no necesita ni paralelo ni cadena.
    if len(specialists) > 1:
        try:
            from app.execution.specialist_batch import _execute_chain, _execute_parallel     # Pro: varios a la vez / en serie
        except ImportError:                                                           # Lite empaquetado: sin el módulo de Pro
            logger.warning("Varios especialistas pedidos pero este paquete es Lite: se ejecuta solo el primero.")
            specialists = specialists[:1]
        else:
            if strategy == "chain":
                return await _execute_chain(specialists, prompt, config)
            return await _execute_parallel(specialists, prompt, config)

    spec = specialists[0]
    try:
        return [await _call_specialist(spec, prompt, config)]
    except Exception as exc:                                  # noqa: BLE001 — nunca lanza: el error se devuelve estructurado
        logger.error(f"Especialista '{spec.id}' falló con excepción: {exc}")
        return [{"specialist_id": spec.id, "model_name": spec.model_name, "content": "", "latency_ms": 0.0,
                 "success": False, "error": str(exc)}]


async def _retry_json_actions(content: str, payload: dict, ollama_url: str, timeout) -> str:
    """P13: si el JSON de acciones no valida, se devuelve el error exacto al modelo y se permite UN reintento."""
    from app.execution import actions_schema as _as
    _acts, err = _as.parse(content)
    if err is None:
        return content
    p2 = dict(payload)
    p2["messages"] = [*payload["messages"], {"role": "assistant", "content": content},
                      {"role": "user", "content": _as.retry_prompt(err)}]
    try:
        await __import__("app.providers.single_model", fromlist=["ensure_logged"]).ensure_logged(ollama_url, p2.get("model"), donde="executor · reintento JSON")   # un solo LLM
        r = await ollama_wire.post(ollama_url, p2, timeout)
        r.raise_for_status()
        c2 = r.json().get("message", {}).get("content", "") or ""
    except Exception:                                                         # noqa: BLE001
        return content
    return c2 if _as.parse(c2)[1] is None else content                        # si vuelve a fallar, no se hará nada (parse → [])


async def _apply_load_profile(payload: dict, ollama_url: str, config: dict | None) -> None:
    """Usa el mismo presupuesto que se empleó para componer el prompt."""
    from app.context.turn_budget import apply_payload, window

    config = config or {}
    model = payload.get("model") or ""
    level = config.get("power_level")
    budget = (config.get("context_budgets") or {}).get(model)
    if budget is None:
        budget = await window(ollama_url, model, level, config.get("hardware"))
    apply_payload(payload, budget, dynamic=bool(level))


async def _call_specialist(
    specialist: SpecialistProfile,
    prompt: str,
    config: dict,
) -> dict:
    """
    Hace una llamada HTTP async a Ollama para un especialista concreto.

    Esta función NUNCA lanza excepción. Si algo falla, retorna
    un resultado con success=False y el mensaje de error.

    Args:
        specialist: El especialista a ejecutar
        prompt: Texto a procesar
        config: Configuración (ollama_url, temperature, max_tokens, timeout)

    Returns:
        {specialist_id, model_name, content, latency_ms, success, error}
    """
    t_start = time.perf_counter()

    ollama_url = config.get("ollama_url") or _ollama_url()
    temperature = config.get("temperature")
    max_tokens = config.get("max_tokens")
    timeout = config.get("timeout", 120)

    # Si hay herramientas MCP conectadas, usar el ciclo de tool-calling: el
    # modelo puede pedir herramientas (crear archivos, leer web, etc.) y se
    # ejecutan de verdad. Solo si hay al menos una herramienta disponible.
    mcp_manager = config.get("mcp_manager")
    from app.core.capabilities import tools_ok as _tools_ok          # P22: medido > declarado > nombre
    if mcp_manager is not None and _tools_ok(specialist.model_name)[0]:
        try:
            # Solo con conectores reales: las herramientas integradas de archivos
            # están siempre y duplicarían los bloques andromeda:write.
            from app.mcp.mode import configured_mode, plan_for_session as _plan_tools
            from app.core.toolset_sid import toolset_session_key as _ts_key
            from app.mcp.spill import limit_for as _spill_limit_for
            from app.mcp.spill import limit_tokens_for as _spill_tokens_for
            _defer = None
            _elegidas = []
            if getattr(mcp_manager, "has_external_tools", False):
                _m, _elegidas, _defer = _plan_tools(mcp_manager.tools, config.get("user_prompt") or prompt, specialist.model_name,
                                                    mode=configured_mode(config), num_ctx=config.get("num_ctx"),
                                                    session_id=_ts_key(config, specialist.model_name), config=config)
                if _defer is not None:
                    _elegidas = _defer.loaded_tools() or list(_defer.available.values())[:1]
            if _elegidas:
                from app.execution.mcp_executor import MCPExecutor
                _execu = MCPExecutor(mcp_manager, metrics=config.get("metrics"), tools=_elegidas, deferred=_defer,
                                     spill_limit=_spill_limit_for(specialist.model_name),
                                     spill_tokens=_spill_tokens_for(specialist.model_name, config.get("num_ctx")))
                final_text, tool_log = await _execu.run_with_tools(
                    prompt=prompt,
                    model_name=specialist.model_name,
                    system_prompt=with_identity(specialist.system_prompt, specialist.id, specialist.model_name,
                                     user_prompt=config.get("craft_text") or prompt),
                    ollama_url=ollama_url,
                )
                return {
                    "specialist_id": specialist.id,
                    "model_name": specialist.model_name,
                    "content": final_text,
                    "latency_ms": (time.perf_counter() - t_start) * 1000,
                    "success": True,
                    "error": None,
                    "tool_calls": tool_log,
                }
        except Exception as exc:
            logger.warning(f"Tool-calling MCP falló, usando chat normal: {exc}")

    # Construir el payload para la API de Ollama
    payload = {
        "model": specialist.model_name,
        "messages": [
            {
                "role": "system",
                # El system prompt del especialista + identidad de Andromeda
                "content": with_identity(specialist.system_prompt, specialist.id, specialist.model_name,
                                     user_prompt=config.get("craft_text") or prompt),
            },
            {
                "role": "user",
                "content": prompt,
            },
        ],
        "options": _tuned_options({
            "temperature": temperature,
            # num_predict es el nombre de Ollama para max_tokens
            "num_predict": max_tokens,
        }, config),
        # stream=False: esperamos la respuesta completa
        # (staircase streaming se implementa en streaming.py en Fase 1)
        "stream": False,
        # keep_alive: mantiene el modelo en memoria entre mensajes. Sin
        # esto Ollama lo descarga a los 5 minutos y la siguiente pregunta
        # paga la recarga completa desde disco: con un modelo de 14-27B eso
        # son decenas de segundos, y es la causa principal de que el p95 se
        # dispare mientras el p50 parece razonable.
        "keep_alive": _keep_alive(),
    }
    await _apply_load_profile(payload, ollama_url, config)
    # C3: mismo criterio de razonamiento que el streaming. Antes este camino (el de la app de escritorio sin streaming) nunca
    # enviaba `think`: gemma4 razonaba siempre (≈1.100 tokens ocultos y 24 s para una pregunta de una línea en nivel bajo).
    from app.providers import reasoning as _reasoning
    _reasoning.apply(payload, specialist.model_name, (config or {}).get("power_level"))
    # P13: con la bandera `andromeda_actions_json` y si el usuario pide tocar archivos, la salida se pide como JSON con el
    # esquema de acciones (camino principal); si no valida, UN reintento con el error exacto.
    _json_actions = False
    try:
        from app.execution import actions_schema as _as
        from app.platform_support.flags import get_flag as _gf
        _st = (config or {}).get("settings")
        if _st is not None and _gf(_st, "andromeda_actions_json") and _as.wants_file_change(prompt):
            payload["format"] = _as.format_schema()
            _json_actions = True
    except Exception:                                                     # noqa: BLE001 — nunca rompe el chat
        _json_actions = False

    try:
        # Retry con backoff ante caídas transitorias de conexión: Ollama puede
        # estar arrancando o reiniciándose. Reintentamos hasta 3 veces (0.5s,
        # 1s, 2s) SOLO en errores de conexión; otros errores no se reintentan.
        from app.providers import single_model as _sm
        await _sm.ensure_logged(ollama_url, payload.get("model"), donde="executor")
        _max_retries = 3
        _last_connect_err = None
        for _attempt in range(_max_retries):
            try:
                response = await ollama_wire.post(ollama_url, payload, timeout)
                response.raise_for_status()
                _last_connect_err = None
                break
            except httpx.ConnectError as _ce:
                _last_connect_err = _ce
                if _attempt < _max_retries - 1:
                    _wait = 0.5 * (2 ** _attempt)
                    logger.warning(
                        f"Ollama no responde (intento {_attempt+1}/{_max_retries}); "
                        f"reintento en {_wait:.1f}s…"
                    )
                    await asyncio.sleep(_wait)
        if _last_connect_err is not None:
            raise _last_connect_err

        data = response.json()

        # Extraer el contenido de la respuesta
        content = data.get("message", {}).get("content", "")
        if not content:
            content = data.get("response", "")  # Formato alternativo de Ollama
        if _json_actions:
            content = await _retry_json_actions(content, payload, ollama_url, timeout)

        latency_ms = (time.perf_counter() - t_start) * 1000

        logger.debug(
            f"Especialista '{specialist.id}' completado: "
            f"{latency_ms:.0f}ms, {len(content)} chars"
        )

        return {
            "specialist_id": specialist.id,
            "model_name": specialist.model_name,
            "content": content,
            "latency_ms": round(latency_ms, 1),
            "success": True,
            "error": None,
        }

    except httpx.TimeoutException:
        latency_ms = (time.perf_counter() - t_start) * 1000
        error_msg = f"Timeout después de {timeout}s"
        logger.warning(f"Especialista '{specialist.id}': {error_msg}")
        return {
            "specialist_id": specialist.id,
            "model_name": specialist.model_name,
            "content": "",
            "latency_ms": round(latency_ms, 1),
            "success": False,
            "error": error_msg,
        }

    except httpx.HTTPStatusError as exc:
        latency_ms = (time.perf_counter() - t_start) * 1000
        _model_missing = exc.response.status_code == 404
        if _model_missing:
            error_msg = (
                f"Modelo '{specialist.model_name}' no encontrado en Ollama. "
                f"Ejecuta: ollama pull {specialist.model_name}"
            )
        else:
            from app.providers.inference_backend import explain_error
            try:
                _txt = exc.response.json().get("error") or exc.response.text
            except Exception:                                 # noqa: BLE001
                _txt = exc.response.text
            error_msg = explain_error(exc.response.status_code, str(_txt), specialist.model_name)
        logger.error(f"Especialista '{specialist.id}': {error_msg}")
        return {
            "specialist_id": specialist.id,
            "model_name": specialist.model_name,
            "content": "",
            "latency_ms": round(latency_ms, 1),
            "success": False,
            "error": error_msg,
            "model_missing": _model_missing,
        }

    except httpx.ConnectError:
        latency_ms = (time.perf_counter() - t_start) * 1000
        error_msg = (
            "No se detecta Ollama en ejecución. Ábrelo (o ejecuta 'ollama serve') "
            "y reintenta — Andromeda volverá a conectar automáticamente."
        )
        logger.error(f"Especialista '{specialist.id}': Ollama offline en '{ollama_url}'")
        return {
            "specialist_id": specialist.id,
            "model_name": specialist.model_name,
            "content": "",
            "latency_ms": round(latency_ms, 1),
            "success": False,
            "error": error_msg,
            "ollama_offline": True,
        }

    except Exception as exc:
        # Captura cualquier otro error inesperado
        latency_ms = (time.perf_counter() - t_start) * 1000
        error_msg = f"Error inesperado: {type(exc).__name__}: {str(exc)}"
        logger.error(f"Especialista '{specialist.id}': {error_msg}", exc_info=True)
        return {
            "specialist_id": specialist.id,
            "model_name": specialist.model_name,
            "content": "",
            "latency_ms": round(latency_ms, 1),
            "success": False,
            "error": error_msg,
        }


# ── Señales de que el fallo es por CARGA (no por configuración) ─────────────
# Si el modelo no arranca porque el equipo no puede con él (memoria, timeout,
# error del runtime), tiene sentido reintentar con uno más ligero. Un 404
# (modelo no descargado) NO es de carga: ahí no reintentamos, avisamos.
_LOAD_ERROR_SIGNS = (
    "timeout", "out of memory", "oom", "memory", "cuda", "killed",
    "500", "503", "unavailable", "failed to load", "no space",
)


def _is_load_error(error: str | None) -> bool:
    if not error:
        return False
    e = error.lower()
    return any(sign in e for sign in _LOAD_ERROR_SIGNS)


async def call_with_fallback(
    specialist: SpecialistProfile,
    prompt: str,
    config: dict,
    *,
    level: str,
    models_by_level: dict[str, str],
) -> dict:
    """Ejecuta el especialista y, si falla por CARGA, reintenta bajando de nivel.

    En Lite el orquestador lineal elige un nivel de potencia. Si el modelo de ese
    nivel no arranca porque el hardware/software no lo soporta (out of memory,
    timeout, error del runtime), en vez de devolver un error al usuario probamos
    el modelo del nivel inmediatamente inferior, y así sucesivamente hasta 'low'.

    Args:
        level: nivel de potencia elegido por el orquestador (low/mid/high/ultra).
        models_by_level: mapa {nivel: model_name} con los modelos disponibles.

    Returns el primer resultado con éxito; si todos fallan, el último error, e
    incluye 'downgraded_to' si tuvo que bajar de nivel (para que la UI lo sepa).
    """
    from app.core.linear_orchestrator import fallback_chain

    available = {lv for lv, m in (models_by_level or {}).items() if m}
    chain = fallback_chain(level, available or None)

    last = None
    original_level = level
    for i, lv in enumerate(chain):
        model = (models_by_level or {}).get(lv)
        if not model:
            continue
        spec = specialist
        if spec.model_name != model:
            import copy
            spec = copy.copy(specialist)
            spec.model_name = model

        result = await _call_specialist(spec, prompt, config)

        if result.get("success"):
            if i > 0:  # tuvimos que bajar de nivel
                result["downgraded_from"] = original_level
                result["downgraded_to"] = lv
                logger.info(f"Fallback: '{original_level}' no arrancó, "
                            f"respondido con nivel '{lv}' ({model})")
            return result

        last = result
        # Si NO es error de carga (p.ej. modelo no descargado), no tiene sentido
        # seguir bajando: el problema no es la potencia. Devolvemos el error.
        if not _is_load_error(result.get("error")):
            return result
        logger.warning(f"Nivel '{lv}' falló por carga ({result.get('error')}); "
                       f"probando un nivel más ligero…")

    # Todos los niveles fallaron
    if last is not None:
        last["fallback_exhausted"] = True
    return last or {
        "specialist_id": specialist.id, "model_name": specialist.model_name,
        "content": "", "latency_ms": 0.0, "success": False,
        "error": "No se pudo ejecutar ningún nivel de potencia disponible.",
    }

