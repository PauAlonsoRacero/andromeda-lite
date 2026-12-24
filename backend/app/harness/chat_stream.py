"""
streaming.py — Staircase streaming de Andromeda.

Implementa el streaming real token a token desde Ollama hacia el cliente SSE.

Fase 0 (este archivo): streaming completo — lanza todos los especialistas
en paralelo, el primero que genera tokens los envía al cliente inmediatamente.
El cliente ve tokens aparecer en <800ms en T2 en lugar de esperar 10-25s.

Arquitectura del staircase:
  1. Lanzar N streams de Ollama simultáneamente (asyncio.gather)
  2. El primer especialista que genera un token → enviarlo al cliente (TTFT)
  3. Continuar recibiendo tokens de todos en paralelo
  4. Cuando todos terminan → invocar merger con los outputs completos
  5. Enviar chunk final con metadata (trace_id, latencias, estrategia)

Protocolo SSE al cliente:
  data: {"chunk_id":"...","request_id":"...","content":"token","specialist_id":"sw-eng","is_final":false}
  data: {"chunk_id":"...","request_id":"...","content":"","is_final":true,"metadata":{...}}
  data: [DONE]

Uso desde chat.py:
    async for chunk in staircase_stream(specialists, prompt, config, request_id):
        yield f"data: {json.dumps(chunk)}\n\n"
    yield "data: [DONE]\n\n"
"""

import asyncio
import contextlib
import json
import logging
import time
import uuid
from typing import AsyncGenerator

import httpx
from app.ollama_resolver import ollama_url as _ollama_url

from app.providers.output_filters import ThinkSplitter
from app.core.toolset_sid import toolset_session_key as toolset_session_key
from app.models.schemas import SpecialistProfile
from app.specialists.identity import with_identity

logger = logging.getLogger("andromeda.streaming")


try:
    from app.observability import diagnostics as diag
except Exception:                                        # pragma: no cover
    class _Nulo:
        @staticmethod
        def log(*a, **k): pass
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



_QUEUE_MAX = 256          # AME-007: tokens en vuelo entre los productores (Ollama) y el consumidor (SSE)


async def staircase_stream(
    specialists: list[SpecialistProfile],
    prompt: str,
    config: dict,
    request_id: str,
    use_output_ai: bool = False,
    output_model: str | None = None,
    escalation: dict | None = None,
) -> AsyncGenerator[dict, None]:
    """
    Genera chunks SSE en streaming real token a token.

    Lanza N llamadas a Ollama simultáneamente usando asyncio.
    Los tokens del primer especialista en responder se envían inmediatamente.
    El TTFT típico en T2 es <800ms vs 10-25s en modo no-streaming.

    Args:
        specialists:  Lista de especialistas a ejecutar
        prompt:       Prompt del usuario
        config:       {ollama_url, temperature, max_tokens, timeout, strategy}
        request_id:   UUID del request (para correlación)

    Yields:
        Dicts con la estructura de ChatChunk — listos para serializar como SSE.
        El último chunk tiene is_final=True y lleva los metadatos completos.
    """
    ollama_url  = config.get("ollama_url") or _ollama_url()
    temperature = config.get("temperature")
    max_tokens  = config.get("max_tokens")
    timeout_s   = config.get("timeout",     120)
    strategy    = config.get("strategy",    "single")

    # Verificar que la URL de Ollama funciona; si no, re-resolver entre candidatas.
    # Esto garantiza que el chat use la URL correcta aunque settings esté desfasado.
    from app.ollama_resolver import resolve_ollama_url
    resolved = await resolve_ollama_url(ollama_url)
    if resolved:
        ollama_url = resolved

    t_start = time.perf_counter()
    ttft_ms = None

    # Almacena el output completo de cada especialista para el merger posterior
    outputs: dict[str, str]   = {}
    thoughts: dict[str, str]  = {}       # razonamiento de cada IA (se muestra plegado en el mensaje)
    usages: dict[str, dict]   = {}       # P44/P64: MEDIDOS por Ollama (último trozo)
    ctxinfo: dict[str, dict]  = {}       # 15-dic: contexto/nivel de cada IA, para sugerir subir la potencia del mismo modelo
    latencies: dict[str, float] = {}
    errors: dict[str, str]    = {}

    # Cola compartida donde todos los streams depositan sus tokens
    # (specialist_id, token_text) o (specialist_id, None) cuando termina
    # AME-007: los tokens se acotan con créditos (backpressure: el productor espera si el consumidor va lento) y las señales de fin
    # NO consumen crédito ni bloquean (`put_nowait` en cola sin tope): así el `finally` de un productor cancelado nunca se cuelga.
    queue: asyncio.Queue = asyncio.Queue()
    _creditos = asyncio.Semaphore(_QUEUE_MAX)

    # Última señal del modelo, aunque no se muestre: razonar (en incógnito no se enseña) no es estar colgado.
    ultima_senal = time.monotonic()

    def _senal() -> None:
        nonlocal ultima_senal
        ultima_senal = time.monotonic()

    async def _put_tok(sid: str, texto: str, *, thinking: bool = False) -> None:
        await _creditos.acquire()
        queue.put_nowait((sid, texto, 'thinking' if thinking else False))

    def _fin(sid: str) -> None:
        queue.put_nowait((sid, None, True))

    @contextlib.asynccontextmanager
    async def _slot(base, model):
        from app.providers import single_model as sm
        waiting = len(specialists) == 1 and sm.generation_busy(base, model)
        if waiting:
            queue.put_nowait((None, "queued", None))
        async with sm.generation_slot(base, model):
            if waiting:
                queue.put_nowait((None, "thinking", None))
            yield

    async def stream_specialist(specialist: SpecialistProfile) -> None:
        """
        Llama a la API de streaming de Ollama y pone cada token en la cola.
        Nunca lanza excepción al exterior.
        """
        t0 = time.perf_counter()
        accumulated = ""
        # Quita la frase "Hoy es…, y son las HH:MM" que algunos modelos recitan.
        from app.providers.output_filters import DateEchoFilter
        _filtro_fecha = DateEchoFilter()

        # ── Herramientas MCP ──────────────────────────────────────────────
        # Si hay herramientas conectadas y el modelo sabe usarlas, se resuelve
        # el bucle de herramientas (mismo que el camino sin streaming) y la
        # respuesta final se emite a trozos. Antes el streaming no tenía este
        # paso: en el navegador las herramientas MCP no funcionaban nunca.
        _mcp = config.get("mcp_manager")
        _mcp_visible: list[str] = []        # AME-006: texto ya enviado al usuario por la rama MCP
        _mcp_llamadas: list = []            # AME-006: llamadas a herramientas intentadas (pueden haber tenido efectos)
        if _mcp is not None:
            try:
                from app.models.catalog import supports_tools as _st
                _sel = []
                _defer = None
                from app.mcp.spill import limit_for as _spill_limit_for
                from app.mcp.spill import limit_tokens_for as _spill_tokens_for
                # Con imágenes no se entra en el bucle de herramientas: construye
                # sus propios mensajes sin ellas, y en un registro real el modelo
                # de visión nunca llegó a recibirlas ("no puedo ver imágenes").
                if (_st(specialist.model_name) and getattr(_mcp, "has_external_tools", False)
                        and not config.get("images")):
                    from app.mcp.mode import configured_mode, plan_for_session as _plan_tools
                    # Solo el mensaje del usuario: el prompt completo incluye historial
                    # y resultados web, y sus palabras activaban herramientas sin motivo.
                    _modo_h, _sel, _defer = _plan_tools(_mcp.tools, config.get("user_prompt") or prompt, specialist.model_name,
                                                        mode=configured_mode(config), num_ctx=config.get("num_ctx"),
                                                        session_id=toolset_session_key(config, specialist.model_name), config=config)
                    if _defer is not None:
                        _sel = _defer.loaded_tools() or list(_defer.available.values())[:1]      # entra al bucle; el esquema va diferido
                    diag.log("mcp", f"herramientas relevantes: {len(_sel)} de {len(_mcp.tools)}",
                             data={"elegidas": [t.name for t in _sel]},
                             level="info" if _sel else "warn")
                if _sel:
                    from app.execution.mcp_executor import MCPExecutor
                    async def _emitir(trozo: str) -> None:
                        _l = _filtro_fecha.feed(trozo)
                        if _l:
                            _mcp_visible.append(_l)
                            await _put_tok(specialist.id, _l)

                    _ex = MCPExecutor(
                        _mcp, metrics=config.get("metrics"), tools=_sel, deferred=_defer,
                        spill_limit=_spill_limit_for(specialist.model_name),
                        spill_tokens=_spill_tokens_for(specialist.model_name, config.get("num_ctx")))
                    _orig_run = _ex._run_tool_calls

                    async def _espia(llamadas, *a, **k):          # AME-006: constancia de que se intentó una herramienta (con o sin efecto)
                        _mcp_llamadas.extend(llamadas or [])
                        return await _orig_run(llamadas, *a, **k)
                    _ex._run_tool_calls = _espia

                    # En streaming: el texto aparece a medida que se genera y
                    # solo se retiene lo que pueda ser una llamada a herramienta.
                    # AME-008: toda la generación (todas las rondas) va dentro de UN turno del endpoint; el `ensure` interno del
                    # ejecutor reconoce al dueño y no vuelve a pedir el candado.
                    async with _slot(ollama_url, specialist.model_name):
                        final_text, tool_log = await _ex.stream_with_tools(
                            prompt=prompt,
                            model_name=specialist.model_name,
                            system_prompt=with_identity(
                                specialist.system_prompt, specialist.id,
                                specialist.model_name, user_prompt=config.get("craft_text") or prompt),
                            ollama_url=ollama_url,
                            on_token=_emitir,
                            on_frame=_senal,
                            options=_tuned_options(
                                {"temperature": temperature, "num_predict": max_tokens}, config),
                            keep_alive=_keep_alive(),
                        )
                    diag.log("mcp", f"respuesta con herramientas: {len(tool_log or [])} llamadas",
                             data={"herramientas": [t.get("tool") for t in (tool_log or [])]},
                             level="success")
                    _resto = _filtro_fecha.flush()
                    if _resto:
                        _mcp_visible.append(_resto)
                        await _put_tok(specialist.id, _resto)
                    # AME-005: cierre común (mismo resultado interno que la rama directa). Uso de tokens: Ollama no se mide aquí
                    # (varias rondas) → NO se inventa un 0: la entrada de `usages` queda ausente = desconocido.
                    _texto = "".join(_mcp_visible).strip() or (final_text or "").strip()
                    _incompleto = bool(getattr(_ex, "stream_incompleto", False))
                    if _texto:
                        outputs[specialist.id] = _texto
                    latencies[specialist.id] = round((time.perf_counter() - t0) * 1000, 1)
                    if _incompleto:
                        errors[specialist.id] = "Respuesta con herramientas incompleta (stream cortado); no se ejecutaron más herramientas"
                    _fin(specialist.id)
                    return
            except Exception as exc:                      # noqa: BLE001
                if _mcp_visible or _mcp_llamadas:
                    # AME-006: ya hubo texto visible o se intentaron herramientas (posibles efectos): NO se reintenta sin ellas
                    # (duplicaría texto y/o efectos). Error parcial explícito con lo que el usuario ya vio.
                    logger.error(f"Herramientas MCP fallaron a mitad de respuesta; sin reintento: {exc}")
                    diag.log("mcp", "bucle de herramientas falló tras salida/efectos; sin reintento", detail=str(exc), level="error")
                    _texto = "".join(_mcp_visible).strip()
                    if _texto:
                        outputs[specialist.id] = _texto
                    latencies[specialist.id] = round((time.perf_counter() - t0) * 1000, 1)
                    errors[specialist.id] = (f"Las herramientas fallaron tras emitir salida o intentar acciones ({len(_mcp_llamadas)} llamadas): "
                                             f"{exc}. No se reintentó para no repetir efectos")
                    _fin(specialist.id)
                    return
                logger.warning(f"Herramientas MCP fallaron en streaming, sigo sin ellas: {exc}")
                diag.log("mcp", "bucle de herramientas falló", detail=str(exc), level="warn")

        payload = {
            "model": specialist.model_name,
            "messages": [
                {"role": "system", "content": with_identity(specialist.system_prompt, specialist.id, specialist.model_name,
                                     user_prompt=config.get("craft_text") or prompt) + _multistep_hint(config.get("user_prompt") or prompt)},
                _mensaje_usuario(prompt, config),
            ],
            # Opciones ajustadas al hardware real (contexto, hilos, capas en
            # GPU). Ollama usa valores conservadores porque no sabe en qué
            # máquina corre; Andromeda sí lo sabe.
            "options": _tuned_options(
                {"temperature": temperature, "num_predict": max_tokens}, config),
            "stream": True,
            # keep_alive: mantiene el modelo en memoria entre mensajes. Sin
            # esto Ollama lo descarga a los 5 minutos y la siguiente pregunta
            # paga la recarga completa desde disco: con un modelo de 14-27B eso
            # son decenas de segundos, y es la causa principal de que el p95 se
            # dispare mientras el p50 parece razonable.
            "keep_alive": _keep_alive(),   # ← modo streaming de Ollama: NDJSON
        }
        from app.context.turn_budget import apply_payload, window

        level = config.get("power_level")
        budget = (config.get("context_budgets") or {}).get(specialist.model_name)
        if budget is None:
            budget = await window(ollama_url, specialist.model_name, level, config.get("hardware"))
        apply_payload(payload, budget, dynamic=bool(level))
        ctxinfo[specialist.id] = {**budget, "num_ctx": payload["options"].get("num_ctx")}
        diag.log("power", f"contexto: {budget['num_ctx']} ({budget['motivo']})",
                 data={"modelo": specialist.model_name, "nivel": level})
        # Mismo modelo, más o menos cómputo: el nivel de potencia decide si
        # razona antes de responder (qwen3, gpt-oss, deepseek-r1…).
        from app.providers import reasoning as _reasoning
        _reasoning.apply(payload, specialist.model_name, config.get("power_level"))
        if "think" in payload:
            diag.log("power", f"razonamiento: {payload['think']}",
                     data={"modelo": specialist.model_name,
                           "nivel": config.get("power_level")})

        # AME-008: el turno del endpoint (`generation_slot`) se toma ANTES de la petición y se retiene hasta el final del stream
        # (antes: `ensure_logged(...)` y luego el HTTP fuera de cualquier turno). Un solo dueño; se libera en el `finally`.
        _pila = contextlib.AsyncExitStack()
        _tok_n, _t_inicio = 0, time.perf_counter()
        _ttft = None
        _eval_n, _eval_ns = None, None
        try:
            await _pila.enter_async_context(_slot(ollama_url, specialist.model_name))
            from app.providers import guarded_stream
            diag.log("ollama", f"petición a {specialist.model_name}",
                     data={
                         "url": ollama_url,
                         "opciones": payload.get("options", {}),
                         "keep_alive": payload.get("keep_alive"),
                         "mensajes": len(payload.get("messages", [])),
                         "system_chars": len(payload.get("messages", [{}])[0].get("content", "")),
                         "prompt_chars": len(prompt or ""),
                         "timeout_s": timeout_s,
                     },
                     detail="\n\n".join(f"[{m.get('role')}]\n{m.get('content', '')}" for m in payload.get("messages", [])), private=True)
            _pensamiento: list[str] = []
            _thought_chars = 0
            _think = ThinkSplitter()
            async with contextlib.aclosing(guarded_stream.frames(ollama_url, payload, timeout_s)) as frames:
                async for data in frames:
                    _senal()
                    # Ollama envía: {"message":{"content":"token"},"done":false}
                    token = data.get("message", {}).get("content", "")
                    _piensa = data.get("message", {}).get("thinking")
                    if isinstance(_piensa, str) and _thought_chars < 30_000:
                        piece = _piensa[:30_000 - _thought_chars]
                        _thought_chars += len(piece)
                        _pensamiento.append(piece)
                        if len(specialists) == 1 and not config.get("incognito"):
                            await _put_tok(specialist.id, piece, thinking=True)
                    done  = data.get("done", False)

                    if token:
                        accumulated += token
                        _tok_n += 1                   # trozos (tokens reales: `eval_count`)
                        if _ttft is None:
                            import time as _t
                            # Desde que se envió la petición (t0), no desde que
                            # llegaron las cabeceras: así incluye la carga del
                            # modelo y el procesado del prompt, que es la espera real.
                            _ttft = (_t.perf_counter() - t0) * 1000
                            diag.log("ollama", "primer token recibido",
                                     data={"modelo": specialist.model_name},
                                     duration_ms=_ttft,
                                     level="success" if _ttft < 5000 else "warn")
                        # No emitir en vivo el monólogo interno de modelos de razonamiento (<think>…</think>), aunque las
                        # etiquetas lleguen partidas entre trozos (AME-007): ThinkSplitter retiene solo el sufijo ambiguo.
                        _vis, _pen = _think.feed(token)
                        if _pen:
                            _pensamiento.append(_pen)
                        if _vis:
                            _limpio = _filtro_fecha.feed(_vis)
                            if _limpio:
                                await _put_tok(specialist.id, _limpio)

                    if done:
                        usages[specialist.id] = {k: data[k] for k in ("prompt_eval_count", "eval_count")
                                                 if isinstance(data.get(k), int)}
                        if data.get("done_reason") in ("length", "loop"):
                            usages[specialist.id]["truncated"] = data["done_reason"]
                        if usages[specialist.id]:             # tiempos de Ollama
                            usages[specialist.id] |= {k: data[k] for k in ("total_duration", "load_duration", "prompt_eval_duration",
                                                                           "eval_duration") if isinstance(data.get(k), int)}
                        if isinstance(data.get("eval_count"), int):
                            _eval_n = data["eval_count"]
                        if isinstance(data.get("eval_duration"), int) and data["eval_duration"] > 0:
                            _eval_ns = data["eval_duration"]
                        break

            _vis, _pen = _think.flush()
            if _pen:
                _pensamiento.append(_pen)
            if _vis:
                _limpio = _filtro_fecha.feed(_vis)
                if _limpio:
                    await _put_tok(specialist.id, _limpio)

            # Especialista terminó correctamente.
            # Modelos de razonamiento (deepseek-r1, qwq...) emiten <think>...</think>
            # con su monólogo interno. Lo retiramos del resultado guardado para
            # que el merger y el historial queden limpios.
            import re as _re
            clean = _re.sub(r"<think>.*?</think>", "", accumulated, flags=_re.DOTALL).strip()
            if not clean:
                clean = accumulated.strip()
            latency = (time.perf_counter() - t0) * 1000
            outputs[specialist.id]   = clean
            _pens = "".join(_pensamiento).strip()
            if _pens:
                thoughts[specialist.id] = _pens[:30_000]
            latencies[specialist.id] = round(latency, 1)
            logger.debug(
                f"[{request_id[:8]}] Stream {specialist.id}: "
                f"{len(accumulated)} chars, {latency:.0f}ms"
            )

        except httpx.TimeoutException:
            errors[specialist.id] = f"Timeout después de {timeout_s}s"
            logger.warning(f"[{request_id[:8]}] Timeout en stream {specialist.id}")
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                errors[specialist.id] = (
                    f"Modelo '{specialist.model_name}' no encontrado. "
                    f"Ejecuta: ollama pull {specialist.model_name}"
                )
            else:
                from app.providers.inference_backend import OllamaRequestError
                errors[specialist.id] = str(exc) if isinstance(exc, OllamaRequestError) else f"HTTP {exc.response.status_code}"
            logger.error(f"[{request_id[:8]}] HTTPError en {specialist.id}: {errors[specialist.id]}")
        except Exception as exc:
            errors[specialist.id] = str(exc)
            logger.error(f"[{request_id[:8]}] Error en stream {specialist.id}: {exc}")
            diag.log("ollama", f"error generando con {specialist.id}",
                     detail=f"{type(exc).__name__}: {exc}", level="error")
        finally:
            # Rendimiento real de la generación: tokens por segundo y tiempo
            # hasta el primer token son las dos métricas que explican si la
            # espera viene de cargar el modelo o de generar.
            try:
                await _pila.aclose()                      # AME-008: se libera el turno del endpoint antes de avisar del fin
            except Exception:                             # noqa: BLE001
                pass
            try:
                _dur = time.perf_counter() - _t_inicio
                # AME-007: tokens reales de Ollama (`eval_count`, `eval_duration`) si llegaron; si no, trozos recibidos (estimación).
                _toks = _eval_n if _eval_n is not None else _tok_n
                _tps = (round(_eval_n / (_eval_ns / 1e9), 1) if _eval_n is not None and _eval_ns
                        else (round(_toks / _dur, 1) if _dur > 0 else 0))
                diag.log("ollama", f"generación terminada: {_toks} tokens",
                         data={
                             "modelo": getattr(specialist, "model_name", "?"),
                             "tokens": _toks,
                             "tokens_medidos": _eval_n is not None,
                             "trozos": _tok_n,
                             "tokens_por_segundo": _tps,
                             "ttft_ms": round(_ttft, 1) if _ttft else None,
                             "respuesta_chars": len(accumulated),
                         },
                         detail=accumulated[:2000], private=True,
                         duration_ms=_dur * 1000, level="success")
            except Exception:                             # noqa: BLE001
                pass
            _resto = _filtro_fecha.flush()
            if _resto:
                try:
                    await _put_tok(specialist.id, _resto)
                except asyncio.CancelledError:
                    _fin(specialist.id)
                    raise
            # Señal de fin para este especialista (nunca bloquea)
            _fin(specialist.id)

    # Lanzar todos los streams en paralelo
    tasks = [asyncio.create_task(stream_specialist(s)) for s in specialists]

    finished = 0
    total    = len(specialists)

    # Mostramos tokens en vivo SOLO con 1 IA y SIN escalado por reintento.
    # Con varias IAs los tokens llegan intercalados (ilegible). Con escalado
    # activo, acumulamos en silencio para evaluar la confianza y poder reintentar
    # en un tier superior antes de mostrar nada.
    escalation_on = bool(escalation and escalation.get("enabled"))
    stream_live = (total == 1) and not escalation_on
    announced: set[str] = set()

    try:
        while finished < total:
            espera = time.monotonic()
            try:
                while True:
                    try:
                        spec_id, token, is_done = await asyncio.wait_for(
                            queue.get(), timeout=max(0.01, max(espera, ultima_senal) + timeout_s - time.monotonic()))
                        break
                    except asyncio.TimeoutError:
                        if time.monotonic() - max(espera, ultima_senal) >= timeout_s:
                            raise
            except asyncio.TimeoutError:
                logger.warning(f"[{request_id[:8]}] Timeout global esperando tokens")
                break

            if is_done == "thinking":
                _creditos.release()
                yield {"chunk_id": str(uuid.uuid4()), "request_id": request_id,
                       "content": "", "specialist_id": spec_id, "is_final": False,
                       "metadata": {"thinking_delta": token}}
                continue

            if is_done is None:
                yield {"chunk_id": str(uuid.uuid4()), "request_id": request_id,
                       "content": "", "specialist_id": None, "is_final": False,
                       "metadata": {"phase": token}}
                continue
            if not is_done:
                _creditos.release()                       # AME-007: el token salió de la cola
            if is_done:
                finished += 1
                # En multi-IA, informar del progreso (X de N IAs listas)
                if not stream_live:
                    yield {
                        "chunk_id":      str(uuid.uuid4()),
                        "request_id":    request_id,
                        "content":       "",
                        "specialist_id": spec_id,
                        "is_final":      False,
                        "metadata":      {"stage": "progress", "done": finished, "total": total},
                    }
                continue

            if ttft_ms is None:
                ttft_ms = round((time.perf_counter() - t_start) * 1000, 1)
                logger.info(f"[{request_id[:8]}] TTFT: {ttft_ms}ms (spec={spec_id})")

            if stream_live:
                # 1 IA: streaming fluido token a token.
                yield {
                    "chunk_id":      str(uuid.uuid4()),
                    "request_id":    request_id,
                    "content":       token,
                    "specialist_id": spec_id,
                    "is_final":      False,
                    "metadata":      {},
                }
            else:
                # Multi-IA: no emitir el token crudo. Anunciar una vez qué IA arrancó
                # (para el indicador de progreso del frontend) y acumular en silencio.
                if spec_id not in announced:
                    announced.add(spec_id)
                    yield {
                        "chunk_id":      str(uuid.uuid4()),
                        "request_id":    request_id,
                        "content":       "",
                        "specialist_id": spec_id,
                        "is_final":      False,
                        "metadata":      {"stage": "working", "specialist": spec_id},
                    }
    finally:
        # 9.8.2 · si el consumidor se va (cliente desconectado, GeneratorExit, cancelación) las peticiones a Ollama
        # NO pueden seguir generando: cancelar cierra la conexión y Ollama aborta la generación.
        for _t in tasks:
            if not _t.done():
                _t.cancel()

    # Esperar que todas las tareas terminen limpiamente
    await asyncio.gather(*tasks, return_exceptions=True)

    # Calcular latencia total
    total_latency_ms = round((time.perf_counter() - t_start) * 1000, 1)

    # Si todos fallaron → enviar error
    if not outputs and errors:
        error_msg = "; ".join(f"{k}: {v}" for k, v in errors.items())
        yield {
            "chunk_id":   str(uuid.uuid4()),
            "request_id": request_id,
            "content":    f"\n\n⚠️ Error: {error_msg}",
            "is_final":   True,
            "metadata": {
                "error":        True,
                "error_detail": error_msg,
                "latency_ms":   total_latency_ms,
                "ttft_ms":      ttft_ms or 0,
            },
        }
        return

    # ── ESCALADO POR REINTENTO (Andromeda Orquesta) ──────────────────────────
    # Con 1 IA y escalado activo: si la respuesta tiene baja confianza y queda
    # margen de tier, reintentamos UNA vez con el modelo del tier superior.
    # Es la materialización de "subir escalafones de potencia a conveniencia":
    # se gasta lo mínimo por defecto y solo se escala cuando hace falta.
    escalated_info = None
    if escalation_on and total == 1 and outputs:
        from app.core.confidence import estimate_confidence, should_escalate
        sid0 = next(iter(outputs))
        first_text = outputs[sid0]
        conf = estimate_confidence(prompt, first_text)
        cur_tier = escalation.get("power_tier", 1)
        max_tier = escalation.get("max_tier", 4)
        if should_escalate(conf, cur_tier, max_tier):
            registry = escalation.get("registry")
            hw_tier = escalation.get("hardware_tier", max_tier)
            vram = escalation.get("vram_free_gb", 999.0)
            target_tier = cur_tier + 1
            try:
                # Resolver el modelo del tier superior para ese especialista.
                bigger_model, level = registry.resolve_model_for_tier(
                    sid0, hw_tier, vram, power_tier=target_tier)
                if bigger_model and bigger_model != specialists[0].model_name:
                    logger.info(f"[{request_id[:8]}] Escalado: conf={conf:.2f} "
                                f"→ reintento tier {target_tier} ({bigger_model})")
                    # Reintento con el modelo mayor (no streaming, recogemos todo).
                    retry_out = await _run_single(
                        specialists[0], bigger_model, prompt, config,
                        ollama_url, timeout_s, max_tokens)
                    if retry_out and retry_out.strip():
                        new_conf = estimate_confidence(prompt, retry_out)
                        # Nos quedamos con la mejor de las dos respuestas.
                        if new_conf >= conf:
                            outputs[sid0] = retry_out
                            from app.observability import agent_metrics as _am      # P41
                            _am.inc("router_escalations")
                            escalated_info = {
                                "escalated": True,
                                "from_tier": cur_tier, "to_tier": target_tier,
                                "from_conf": conf, "to_conf": new_conf,
                                "model": bigger_model,
                            }
            except Exception as _ee:
                logger.warning(f"[{request_id[:8]}] Escalado falló: {_ee}")

    # Aplicar merger con los outputs completos
    # Import aquí para evitar circular imports
    from app.core.merger import merge_responses

    merged_content = await merge_responses(
        responses=[
            {
                "specialist_id": sid,
                "content":       content,
                "latency_ms":    latencies.get(sid, 0),
                "success":       True,
                "model_name":    next(
                    (s.model_name for s in specialists if s.id == sid),
                    "unknown"
                ),
            }
            for sid, content in outputs.items()
        ],
        strategy=strategy,
        original_prompt=prompt,
        ollama_url=ollama_url,
        orchestrator_model=config.get("orchestrator_model", ""),
        config=config,
        skip_interpret=bool(use_output_ai and output_model),
    )

    # ── ETAPA 4: RESPUESTA FINAL (fusión + IA de salida) ──────────────────────
    # En multi-IA no se streameó nada crudo, así que aquí emitimos la respuesta
    # final LIMPIA. Con IA de salida: streaming del texto pulido. Sin ella: el
    # resultado de la fusión de una vez.
    # (outputs puede haber sido actualizado por el escalado por reintento)
    streamed_content = "".join(outputs.values())
    multi = (total >= 2)

    if use_output_ai and output_model and merged_content and merged_content.strip():
        from app.providers.output_ai import stream_polished_output
        # En multi-IA la respuesta unificada ES la respuesta (sin separador).
        # En 1-IA (no debería ocurrir aquí) mantenemos un separador suave.
        if not multi:
            yield {
                "chunk_id": str(uuid.uuid4()), "request_id": request_id,
                "content": "\n\n---\n", "specialist_id": "output",
                "is_final": False, "metadata": {"stage": "output_ai"},
            }
        async for tok, done in stream_polished_output(
            user_prompt=prompt,
            fused_content=merged_content,
            output_model=output_model,
            ollama_url=ollama_url,
            timeout=timeout_s,
            max_tokens=max_tokens,
        ):
            if tok:
                yield {
                    "chunk_id":      str(uuid.uuid4()),
                    "request_id":    request_id,
                    "content":       tok,
                    "specialist_id": "output",
                    "is_final":      False,
                    "metadata":      {"stage": "output_ai"},
                }
    elif multi and merged_content and merged_content.strip():
        # Multi-IA sin IA de salida (falló o sin modelo): emitir la fusión limpia.
        yield {
            "chunk_id":      str(uuid.uuid4()),
            "request_id":    request_id,
            "content":       merged_content,
            "specialist_id": "merger",
            "is_final":      False,
            "metadata":      {"stage": "fusion"},
        }
    elif merged_content and merged_content != streamed_content:
        # 1-IA donde el merger refinó (p.ej. iterative_refine): enviar refinado.
        yield {
            "chunk_id":      str(uuid.uuid4()),
            "request_id":    request_id,
            "content":       "\n\n---\n**Respuesta refinada:**\n" + merged_content,
            "specialist_id": "merger",
            "is_final":      False,
            "metadata":      {},

        }
    elif not stream_live and total == 1 and streamed_content.strip():
        # 1 IA con escalado activo: no se streameó en vivo (se acumuló para poder
        # reintentar). Emitir ahora la respuesta final (posiblemente la escalada).
        yield {
            "chunk_id":      str(uuid.uuid4()),
            "request_id":    request_id,
            "content":       streamed_content,
            "specialist_id": next(iter(outputs)),
            "is_final":      False,
            "metadata":      {"stage": "escalated"} if escalated_info else {},
        }

    # Chunk final con todos los metadatos
    # (El tracking MLOps se hace en el route de chat, que tiene acceso al app.state)
    yield {
        "chunk_id":   str(uuid.uuid4()),
        "request_id": request_id,
        "content":    "",
        "is_final":   True,
        "metadata": {
            "specialists_used":    list(outputs.keys()),
            "models_used":         {
                sid: next((s.model_name for s in specialists if s.id == sid),
                          "unknown")
                for sid in outputs.keys()
            },
            "strategy_used":       strategy,
            "latency_ms":          total_latency_ms,
            "ttft_ms":             ttft_ms or 0,
            "latencies_by_spec":   latencies,
            "errors":              errors if errors else None,
            "degraded":            False,
            "degradation_reason":  None,
            "output_ai_used":      bool(use_output_ai and output_model),
            "escalated":           escalated_info,
            **({"thinking": next(iter(thoughts.values()))} if thoughts and len(outputs) == 1 else {}),
            **({"usage": {**next(iter(usages.values())), "measured_at": time.time(), "source": "ollama"}}
               if len(usages) == 1 and next(iter(usages.values())) else {}),
            **_power_suggestion(outputs, ctxinfo, usages, prompt, config),
        },
    }


def _multistep_hint(user_prompt: str) -> str:
    """15-dic: andamiaje para problemas de varios pasos/condiciones (core/multistep). Solo mira el mensaje del usuario."""
    try:
        from app.providers.multistep import hint
        h = hint(user_prompt)
        return ("\n\n" + h) if h else ""
    except Exception:                                           # noqa: BLE001
        return ""


def _power_suggestion(outputs: dict, ctxinfo: dict, usages: dict, prompt: str, config: dict) -> dict:
    """15-dic: con UNA IA, ¿convendría la misma con más potencia (contexto/razonamiento)? → {"power_suggestion": {...}} o {}.
    Solo metadatos (niveles, tamaños de contexto, motivo); nunca contenido. Un fallo aquí nunca rompe la respuesta."""
    if len(outputs) != 1:
        return {}
    try:
        from app.context import escalation as _esc
        sid = next(iter(outputs))
        ci, u = ctxinfo.get(sid), usages.get(sid) or {}
        if not ci:
            return {}
        tope = _esc.turn_max_level(config or {})
        s = _esc.suggest_power(model=ci["model"], level=ci["level"], memory_gb=ci["memory_gb"] or 0.0,
                               model_max_ctx=ci["model_max_ctx"], fit_ctx=ci["fit_ctx"], hardware_max_level=tope,
                               prompt=prompt or "", prompt_tokens=u.get("prompt_eval_count"), num_ctx=ci["num_ctx"])
        return {"power_suggestion": s} if s else {}
    except Exception:                                           # noqa: BLE001
        return {}


async def _run_single(specialist, model_name, prompt, config,
                      ollama_url, timeout_s, max_tokens):
    """
    Ejecuta UN modelo concreto en modo no-streaming y devuelve el texto completo.
    Lo usa el escalado por reintento para regenerar con un modelo de tier superior.
    Filtra el monólogo <think>…</think> de los modelos de razonamiento.
    """
    import re as _re
    from app.providers.inference_tuning import bounded
    temperature = config.get("temperature")
    payload = {
        "model": model_name,
        "messages": [
            {"role": "system", "content": with_identity(specialist.system_prompt, specialist.id, specialist.model_name,
                                     user_prompt=config.get("craft_text") or prompt)},
            {"role": "user",   "content": prompt},
        ],
        "options": bounded(_tuned_options(
            {"temperature": temperature, "num_predict": max_tokens}, config)),
        "stream": False,
        # keep_alive: mantiene el modelo en memoria entre mensajes. Sin
        # esto Ollama lo descarga a los 5 minutos y la siguiente pregunta
        # paga la recarga completa desde disco: con un modelo de 14-27B eso
        # son decenas de segundos, y es la causa principal de que el p95 se
        # dispare mientras el p50 parece razonable.
        "keep_alive": _keep_alive(),
    }
    from app.providers import single_model as _sm
    from app.providers import ollama_wire
    await _sm.ensure_logged(ollama_url, payload.get("model"), donde="chat · sin streaming")
    try:
        diag.log("ollama", f"petición (sin streaming) a {payload.get('model')}",
                 data={"opciones": payload.get("options", {}),
                       "keep_alive": payload.get("keep_alive"),
                       "timeout_s": timeout_s})
        import time as _tt
        _tp = _tt.perf_counter()
        r = await ollama_wire.post(ollama_url, payload, timeout_s)
        diag.log("ollama", f"respuesta HTTP {r.status_code}",
                 duration_ms=(_tt.perf_counter() - _tp) * 1000,
                 level="success" if r.status_code == 200 else "error")
        r.raise_for_status()
        data = r.json()
        text = data.get("message", {}).get("content", "") or ""
        # Quitar el bloque <think>…</think> de modelos de razonamiento
        text = _re.sub(r"<think>.*?</think>", "", text, flags=_re.DOTALL).strip()
        return text
    except Exception:
        return ""



def _mensaje_usuario(prompt: str, config: dict) -> dict:
    """Mensaje del usuario, con las imágenes si el modelo las ve por sí mismo."""
    msg = {"role": "user", "content": prompt}
    imagenes = config.get("images")
    if imagenes:
        from app.providers.vision import strip_data_url
        msg["images"] = [strip_data_url(i) for i in imagenes[:3]]
    return msg
