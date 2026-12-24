"""backend.py — interfaz de inferencia y su única implementación activa (Ollama).

Reglas (Fase 0.3 del maestro 1.2):
  · El agente usa SIEMPRE `/api/chat` (nunca `/v1`, que ignora `num_ctx`) con `num_ctx` explícito.
  · Se envía `truncate: false` y `shift: false` para que un prompt que no cabe NO se recorte en silencio. NO VERIFICADO contra un
    Ollama real (la documentación oficial se contradice): un Ollama que no conozca los campos los ignora, y uno que los conozca
    responde con un HTTP 400 por exceso de contexto. Ese 400 es la señal para compactar y reintentar UNA vez (ver AgentLoop).
    Se apaga con ANDROMEDA_STRICT_CONTEXT=0.
  · Otro motor (p. ej. `llama-server`) sería una segunda implementación de la interfaz; hoy es solo un spike (6.4).
"""
from __future__ import annotations

import os
import re
from typing import Protocol, runtime_checkable

import httpx

from app.providers.turn import ModelReply
from app.providers.turn import StreamIncomplete as StreamIncomplete

# AUD-009: la palabra suelta «context»/«maximum» NO basta (un 400 por un campo/opción llamado «context» no es desbordamiento).
# Solo frases de ventana excedida; y un error que habla de un campo/opción desconocido se excluye aunque las mencione.
_OVERFLOW_RE = re.compile(r"context (length|window|size|limit)|(exceed\w*|over|beyond).{0,40}(context|num_ctx|ctx)|(context|num_ctx|ctx).{0,40}"
                          r"(exceed\w*|too (long|large|small)|overflow)|too long|input length|prompt.{0,30}(too )?(large|long)|"
                          r"maximum context|num_ctx|truncat\w* (prompt|input)", re.I)
_NO_OVERFLOW_RE = re.compile(r"(unknown|invalid|unsupported|unexpected|unrecognized)\s+(field|option|parameter|param|key|argument)|"
                             r"cannot unmarshal|not support|json: ", re.I)
# AUD-009: campos de uso que se registran tal cual cuando el proveedor los envía (los desconocidos se ignoran, no se inventan).
_USAGE_FIELDS = ("prompt_eval_count", "eval_count", "total_duration", "load_duration", "prompt_eval_duration", "eval_duration",
                 "prompt_eval_cached_count", "done_reason")


class OllamaRequestError(httpx.HTTPStatusError):
    """HTTP 4xx de Ollama con su propio mensaje de error y una pista para el usuario (en vez del texto genérico de httpx)."""

    @classmethod
    def from_response(cls, r: httpx.Response, model: str = "") -> "OllamaRequestError":
        return cls(explain_error(r.status_code, _error_text(r), model), request=r.request, response=r)


def explain_error(status: int, text: str, model: str = "") -> str:
    """Mensaje claro para un 4xx de Ollama: qué dijo Ollama y qué puede hacer el usuario."""
    low = (text or "").lower()
    m = f"«{model}»" if model else "El modelo"
    if status == 404 or "not found" in low:
        return f"Ollama no tiene el modelo {m}. Descárgalo en Modelos de IA (o con `ollama pull`)."
    if "tools" in low and ("support" in low or "capab" in low):
        return f"El modelo {m} no admite herramientas. Elige uno con la capacidad «tools» (p. ej. qwen3) o desactiva las herramientas en el menú «+»."
    if "think" in low and ("support" in low or "capab" in low):
        return f"El modelo {m} no admite el modo de razonamiento. Desactívalo en el menú Potencia."
    if "image" in low or "vision" in low or "multimodal" in low:
        return f"El modelo {m} no admite imágenes. Quita la imagen o elige un modelo con visión."
    if "embed" in low or "does not support chat" in low or "not support generate" in low:
        return f"{m} es un modelo de embeddings (sirve para memoria y búsqueda, no para conversar). Elige un modelo de chat en Modelos de IA."
    if any(h in (model or "").lower() for h in ("embed", "nomic", "bge", "minilm")):
        return f"{m} es un modelo de embeddings (sirve para memoria y búsqueda, no para conversar). Elige un modelo de chat en Modelos de IA."
    detail = (text or "").strip().replace("\n", " ")[:220]
    return f"Ollama rechazó la petición (HTTP {status})" + (f": {detail}" if detail else ".") + " Revisa el modelo y las opciones elegidas."


_OPTIONAL_FIELDS = ("think", "truncate", "shift")


class ContextOverflow(Exception):
    """El servidor rechazó la petición porque el prompt no cabe en `num_ctx` (HTTP 400)."""


def strict_context_enabled() -> bool:
    return os.environ.get("ANDROMEDA_STRICT_CONTEXT", "1").strip().lower() not in ("0", "false", "no", "off")


def stream_enabled() -> bool:
    """15.2 · streaming del texto del modelo. ENCENDIDO por defecto (el texto aparece según se genera, como en Claude);
    ANDROMEDA_STREAM=0 lo apaga. Sin probar contra un Ollama real en esta versión."""
    return os.environ.get("ANDROMEDA_STREAM", "1").strip().lower() not in ("0", "false", "no", "off")


@runtime_checkable
class InferenceBackend(Protocol):
    name: str

    async def chat(self, messages: list[dict], opts: dict) -> "ModelReply": ...
    async def embed(self, texts: list[str], model: str) -> list[list[float]]: ...
    async def list_models(self) -> list[str]: ...
    async def capabilities(self, model: str) -> list[str]: ...
    async def context_info(self, model: str) -> dict: ...


REQUIRED_METHODS = ("chat", "embed", "list_models", "capabilities", "context_info")
OPTIONAL_METHODS = ("stream_chat", "health")       # AUD-008: se ofrecen por capacidad; un proveedor sin ellas sigue siendo válido


def backend_capabilities(b) -> dict:
    """Qué métodos obligatorios/opcionales ofrece un backend (los opcionales se consultan, no se suponen)."""
    return {"required": set(REQUIRED_METHODS), "optional": set(OPTIONAL_METHODS),
            "provides": {m for m in OPTIONAL_METHODS if callable(getattr(b, m, None))},
            "constrained": constrained_capability(b)}


def constrained_capability(b) -> dict:
    """AND-91: ¿acepta este backend generación restringida por esquema? Solo se declara (`constrained_mechanism`), nunca se supone:
    un backend sin el atributo NO la ofrece y el bucle usa el validador local (AND-46), que es obligatorio en todos los casos.
    En Lite solo existe el mecanismo `ollama_format` (campo `format` = JSON Schema de /api/chat); GBNF, vLLM `guided_json` y
    xgrammar/outlines NO aplican (Lite = un solo runtime, Ollama). Las APIs alojadas tampoco ofrecen este control."""
    mech = getattr(b, "constrained_mechanism", None)
    return {"supported": bool(mech), "mechanism": mech or None}


class OllamaBackend:
    name = "ollama"
    constrained_mechanism = "ollama_format"        # AND-91: `format` con JSON Schema (opts["format"] → body["format"])

    def __init__(self, base_url: str, model: str = "", *, timeout: float = 300.0, options: dict | None = None,
                 keep_alive: str | int = "30m", strict_context: bool | None = None, think_level: str | None = None) -> None:
        self.base_url, self.model, self.timeout = base_url.rstrip("/"), model, timeout
        self.think_level = think_level                  # 15-dic: nivel de potencia elegido (mismo modelo, más razonamiento)
        self.options, self.keep_alive = dict(options or {}), keep_alive
        self.strict_context = strict_context_enabled() if strict_context is None else strict_context

    def build_chat_body(self, messages: list[dict], opts: dict) -> dict:
        from app.providers.load_profile import PROFILES
        from app.providers.system_merge import merge_system
        messages = merge_system(messages)
        options, ka = PROFILES.apply(self.model, self.options, self.keep_alive, dynamic=bool(self.think_level))          # 9.8.3: mismo perfil en cada petición
        from app.providers import gen_limits

        preferred = options.get("num_predict", gen_limits.resolve(self.model)["num_predict"])
        cap = opts.get("output_cap")
        if isinstance(cap, int) and cap > 0:
            preferred = min(preferred, cap) if preferred and preferred > 0 else cap
        limit = gen_limits.for_window(preferred, num_ctx=options.get("num_ctx"), messages=messages, tools=opts.get("tools"))
        if limit:
            options["num_predict"] = limit
        body: dict = {"model": self.model, "messages": messages, "stream": False, "keep_alive": ka}
        if options:
            body["options"] = options
        if self.strict_context:
            body["truncate"] = False
            body["shift"] = False
        # Los modelos que razonan (qwen3…) gastaban 900–3800 tokens «pensando» en cada respuesta, a veces sin dejar texto (65 s para nada).
        # En el agente se apaga por defecto; ANDROMEDA_AGENT_THINK_LEVEL=high lo vuelve a encender.
        from app.providers import reasoning
        import os as _os
        # EVALUAR-MODOS: si nadie fijó el nivel, la recomendación MEDIDA del perfil del modelo (`harness.think`, solo si se aplicó con
        # `eval.evaluar --aplicar-think`); el agente cuenta como tarea «herramientas» salvo `opts["think_task"]`.
        nivel = opts.get("think_level") or self.think_level or _os.environ.get("ANDROMEDA_AGENT_THINK_LEVEL")
        if not nivel:
            try:
                from app.providers.model_class import think_nivel
                nivel = think_nivel(self.model, opts.get("think_task") or "herramientas")
            except Exception:                                  # noqa: BLE001 — sin perfil legible: lo de siempre
                nivel = None
        reasoning.apply(body, self.model, nivel or "low")
        if opts.get("think_off"):                              # solo se quiere el texto: hay modelos que razonan sin declararlo (Gemma 4 en GGUF) y se comen el tope
            body.setdefault("think", False)
        if "tools" in opts:
            body["tools"] = opts["tools"]
        if "format" in opts:
            body["format"] = opts["format"]
        return body

    async def _chat_stream(self, messages: list[dict], opts: dict) -> "ModelReply":
        """Igual que `chat` pero con `stream: true`: acumula `content` y `tool_calls` y avisa con `opts["on_delta"](texto)` (agrupado).
        El resultado agregado es el mismo que sin streaming. Cancelar la tarea cierra la conexión. NO VERIFICADO contra un Ollama real."""
        import time

        from contextlib import aclosing

        from app.providers import ollama_http
        from app.providers import ollama_wire
        body = {**self.build_chat_body(messages, opts), "stream": True}
        on_delta = opts["on_delta"]
        on_thinking = opts.get("on_thinking")
        content: list[str] = []
        calls: list[dict] = []
        last: dict = {}
        pending, t_last = "", time.monotonic()
        async with ollama_http.session() as c:
            for intento in (1, 2):
                async with ollama_wire.stream(self.base_url, body, ollama_http.timeouts(self.timeout), client=c) as r:
                    if r.status_code >= 400:
                        await r.aread()
                        if r.status_code == 400 and _is_overflow(r):
                            raise ContextOverflow(_error_text(r) or "el prompt no cabe en el contexto")
                        txt = _error_text(r).lower()
                        drop = [k for k in _OPTIONAL_FIELDS if k in body and k in txt and "not support" not in txt] if r.status_code == 400 else []
                        if drop and intento == 1:
                            body = {k: v for k, v in body.items() if k not in drop}
                            continue
                        raise OllamaRequestError.from_response(r, self.model)
                    async with aclosing(ollama_wire.frames(r)) as frames:
                        try:
                            async for d in frames:
                                msg = d.get("message") or {}
                                if msg.get("thinking") and callable(on_thinking):   # 16-dic: razonamiento en vivo (bloque «Pensando»)
                                    on_thinking(msg["thinking"])
                                piece = msg.get("content") or ""
                                if piece:
                                    content.append(piece)
                                    pending += piece
                                    now = time.monotonic()
                                    if len(pending) >= 40 or now - t_last >= 0.08:       # agrupa: no un evento por token
                                        on_delta(pending)
                                        pending, t_last = "", now
                                for tc in msg.get("tool_calls") or []:
                                    fn = tc.get("function") or {}
                                    if fn.get("name"):
                                        calls.append({"name": fn["name"], "arguments": fn.get("arguments") or {}})
                                if d.get("done"):
                                    last = d
                        except StreamIncomplete as exc:
                            if pending:
                                on_delta(pending)
                            raise StreamIncomplete(partial="".join(content)) from exc
                    break
        if pending:
            on_delta(pending)
        if not last:                                                   # sin `done`: ni tool_calls ni «completado»
            raise StreamIncomplete(partial="".join(content))
        usage = {k: last[k] for k in _USAGE_FIELDS if k in last}
        return ModelReply(content="".join(content), tool_calls=calls, usage=usage)

    async def chat(self, messages: list[dict], opts: dict) -> "ModelReply":
        from app.providers import single_model
        async with single_model.generation_slot(self.base_url, self.model):      # Lite: un solo LLM activo; generación serializada por endpoint
            return await self._con_tope(messages, opts)

    async def _con_tope(self, messages: list[dict], opts: dict) -> "ModelReply":
        """HARNESS-RONDA2: tope de PARED por llamada (`gen_limits.max_call_seconds`). Al vencer se corta la petición/stream y se
        devuelve lo recibido marcado `usage.truncated = "time"`, sin llamadas a herramientas a medias (nunca un cuelgue). Ollama
        cortando por `num_predict` llega como `done_reason: length` → `truncated = "length"`."""
        import asyncio

        from app.providers import gen_limits
        tope = gen_limits.resolve(self.model)["max_call_seconds"]
        parcial: list[str] = []
        if callable(opts.get("on_delta")) and stream_enabled():
            orig = opts["on_delta"]

            def _acumula(t):
                parcial.append(t)
                orig(t)
            opts = {**opts, "on_delta": _acumula}
        try:
            r = await (asyncio.wait_for(self._chat_locked(messages, opts), timeout=float(tope)) if tope else self._chat_locked(messages, opts))
        except (asyncio.TimeoutError, TimeoutError):
            return ModelReply(content="".join(parcial), tool_calls=[], usage={"done_reason": "time", "truncated": "time",
                                                                                "max_call_seconds": tope})
        if (r.usage or {}).get("done_reason") == "length":
            r.usage = {**r.usage, "truncated": "length"}
        return r

    async def _chat_locked(self, messages: list[dict], opts: dict) -> "ModelReply":
        if callable(opts.get("on_delta")) and stream_enabled():
            return await self._chat_stream(messages, opts)
        body = self.build_chat_body(messages, opts)
        from app.providers import ollama_http
        from app.providers import ollama_wire
        async with ollama_http.session() as c:
            r = await ollama_wire.post(self.base_url, body, ollama_http.timeouts(self.timeout), client=c)
            if r.status_code == 400 and _is_overflow(r):
                raise ContextOverflow(_error_text(r) or "el prompt no cabe en el contexto")
            if r.status_code == 400:
                # Un Ollama más antiguo/nuevo puede rechazar un campo opcional: se reintenta UNA vez sin los que menciona su error
                txt = _error_text(r).lower()
                drop = [k for k in _OPTIONAL_FIELDS if k in body and k in txt and "not support" not in txt]
                if drop:
                    body = {k: v for k, v in body.items() if k not in drop}
                    r = await ollama_wire.post(self.base_url, body, ollama_http.timeouts(self.timeout), client=c)
            if r.status_code >= 400:
                raise OllamaRequestError.from_response(r, self.model)
            data = r.json()
        msg = data.get("message") or {}
        usage = {k: data[k] for k in _USAGE_FIELDS if k in data}
        calls = []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function") or {}
            if fn.get("name"):
                calls.append({"name": fn["name"], "arguments": fn.get("arguments") or {}})
        return ModelReply(content=msg.get("content") or "", tool_calls=calls, usage=usage)

    async def stream_chat(self, messages: list[dict], opts: dict, on_delta) -> "ModelReply":
        """AUD-008 (capacidad opcional): `chat` con streaming del texto; `on_delta(texto)` recibe los trozos."""
        return await self.chat(messages, {**opts, "on_delta": on_delta})

    async def health(self) -> dict:
        """AUD-008 (capacidad opcional): ¿responde el servidor? Nunca lanza."""
        try:
            n = len(await self.list_models())
            return {"ok": True, "backend": self.name, "models": n}
        except Exception as exc:                                  # noqa: BLE001
            return {"ok": False, "backend": self.name, "error": type(exc).__name__}

    async def embed(self, texts: list[str], model: str) -> list[list[float]]:
        from app.providers import ollama_http
        async with ollama_http.session() as c:
            r = await c.post(f"{self.base_url}/api/embed", json={"model": model, "input": texts}, timeout=ollama_http.timeouts(60))
            r.raise_for_status()
            return r.json().get("embeddings") or []

    async def list_models(self) -> list[str]:
        from app.providers import ollama_http
        async with ollama_http.session() as c:
            r = await c.get(f"{self.base_url}/api/tags", timeout=ollama_http.timeouts(10))
            r.raise_for_status()
            return [m.get("name", "") for m in r.json().get("models", []) if m.get("name")]

    async def _show(self, model: str) -> dict:
        from app.providers import ollama_http
        async with ollama_http.session() as c:
            r = await c.post(f"{self.base_url}/api/show", json={"model": model}, timeout=ollama_http.timeouts(15))
            r.raise_for_status()
            return r.json()

    async def capabilities(self, model: str) -> list[str]:
        return [str(x) for x in (await self._show(model)).get("capabilities") or []]

    async def context_info(self, model: str) -> dict:
        """{"max_context": int|None, "num_ctx_request": int|None}: lo que el modelo admite y lo que pedimos."""
        info = (await self._show(model)).get("model_info") or {}
        mx = next((int(v) for k, v in info.items() if str(k).endswith(".context_length") and isinstance(v, int)), None)
        return {"max_context": mx, "num_ctx_request": self.options.get("num_ctx")}


def _error_text(r: httpx.Response) -> str:
    try:
        j = r.json()
        return str(j.get("error") or j)
    except Exception:                                    # noqa: BLE001
        return r.text[:300]


def _is_overflow(r: httpx.Response) -> bool:
    txt = _error_text(r)
    return bool(_OVERFLOW_RE.search(txt)) and not _NO_OVERFLOW_RE.search(txt)
