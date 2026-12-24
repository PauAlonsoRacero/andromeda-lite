"""core/backend_iface.py — interfaz `Backend` de inferencia y sus dos adaptadores (AD4 BE-01).

Se apoya en lo que ya existe (`app.inference.backend.OllamaBackend` sigue siendo el camino del bucle del agente); aquí se añade la
superficie que necesitan las sondas (BE-02) y la cadena de respaldo (BE-01): listar modelos, `complete()` con streaming,
herramientas, salida estructurada, probabilidades por token, embeddings y parada (evento `cancel`).

Adaptadores: `OllamaAdapter` (por defecto, API nativa /api/chat) y `OpenAICompatAdapter` (llama-server, LM Studio, vLLM… vía
/v1/chat/completions). NINGÚN backend distinto de Ollama se activa sin sondas (ver backend_profiles.is_active).
Todo lo recibido es no confiable: se lee con tolerancia, los errores se resumen (sin cuerpos largos ni cabeceras) y los textos
del modelo nunca conceden permisos. La clave de API, si existe, se lee de una variable de entorno nombrada en el perfil: jamás se guarda.
"""
from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable
from urllib.parse import urlparse

import httpx

from app.providers.system_merge import merge_system


class BackendError(Exception):
    """Fallo del backend (conexión, HTTP, protocolo). `kind`: connect | http | protocol | timeout."""

    def __init__(self, kind: str, msg: str, status: int | None = None):
        super().__init__(msg)
        self.kind, self.status = kind, status


@dataclass
class Completion:
    content: str = ""
    thinking: str = ""
    tool_calls: list[dict] = field(default_factory=list)       # [{"name": str, "arguments": dict}]
    logprobs: list[dict] | None = None                         # [{"token": str, "logprob": float, "top": [{"token","logprob"}]}]
    usage: dict = field(default_factory=dict)                  # prompt_tokens, completion_tokens, cached_tokens (si el servidor lo da)
    deltas: int = 0                                            # trozos de texto recibidos en streaming
    interrupted: bool = False


@runtime_checkable
class Backend(Protocol):
    id: str
    kind: str

    async def version(self) -> str: ...
    async def list_models(self) -> list[str]: ...
    async def complete(self, messages: list[dict], model: str, **kw: Any) -> Completion: ...
    async def embed(self, texts: list[str], model: str) -> list[list[float]]: ...
    async def declared_caps(self, model: str) -> set[str]: ...
    async def declared_context(self, model: str) -> int | None: ...


def _short(txt: Any, n: int = 160) -> str:
    return str(txt or "").replace("\n", " ")[:n]


def _norm_logprobs(items: Any) -> list[dict] | None:
    """Normaliza a [{token, logprob, top:[{token, logprob}]}]. None si el servidor no informó (nulo silencioso)."""
    if not isinstance(items, list) or not items:
        return None
    out = []
    for it in items:
        if not isinstance(it, dict) or "token" not in it:
            continue
        lp = it.get("logprob")
        top = [{"token": str(t.get("token")), "logprob": t.get("logprob")} for t in (it.get("top_logprobs") or []) if isinstance(t, dict)]
        out.append({"token": str(it.get("token")), "logprob": lp if isinstance(lp, (int, float)) else None, "top": top})
    return out or None


def _args(a: Any) -> dict:
    if isinstance(a, dict):
        return a
    try:
        v = json.loads(a) if isinstance(a, str) and a.strip() else {}
        return v if isinstance(v, dict) else {}
    except Exception:                                    # noqa: BLE001
        return {}


def is_loopback(url: str) -> bool:
    h = (urlparse(url).hostname or "").lower()
    return h in ("localhost", "127.0.0.1", "::1") or h.startswith("127.")


class _Base:
    id: str = ""
    kind: str = ""

    def __init__(self, base_url: str, *, backend_id: str = "", timeout: float = 60.0, api_key_env: str | None = None):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._api_key_env = api_key_env
        if backend_id:
            self.id = backend_id

    def _client(self, timeout: float | None = None) -> httpx.AsyncClient:
        h = {}
        key = os.environ.get(self._api_key_env or "", "") if self._api_key_env else ""
        if key:
            h["Authorization"] = f"Bearer {key}"
        t = timeout or self.timeout
        from app.security.netpolicy import guarded_client      # guardia de egress por petición (modo «Sin red», allowlist)
        return guarded_client("backend_chain", headers=h, timeout=httpx.Timeout(connect=5.0, read=t, write=15.0, pool=5.0))

    async def _json(self, method: str, path: str, body: dict | None = None, timeout: float | None = None) -> Any:
        try:
            async with self._client(timeout) as c:
                r = await c.request(method, self.base_url + path, json=body)
        except httpx.TimeoutException as e:
            raise BackendError("timeout", type(e).__name__) from None
        except httpx.HTTPError as e:
            raise BackendError("connect", type(e).__name__) from None
        if r.status_code >= 400:
            raise BackendError("http", f"HTTP {r.status_code}: {_short(r.text)}", r.status_code)
        try:
            return r.json()
        except Exception:                                # noqa: BLE001
            raise BackendError("protocol", "respuesta no JSON") from None


# ── Ollama (API nativa) ──────────────────────────────────────────────────────────────────────────────────────────────────────
class OllamaAdapter(_Base):
    kind = "ollama"
    id = "ollama"

    async def version(self) -> str:
        try:
            return str((await self._json("GET", "/api/version", timeout=5)).get("version") or "unknown")
        except Exception:                                # noqa: BLE001
            return "unknown"

    async def list_models(self) -> list[str]:
        d = await self._json("GET", "/api/tags", timeout=10)
        return [str(m.get("name")) for m in (d.get("models") or []) if isinstance(m, dict) and m.get("name")]

    async def _show(self, model: str) -> dict:
        return await self._json("POST", "/api/show", {"model": model}, timeout=15)

    async def declared_caps(self, model: str) -> set[str]:
        try:
            raw = {str(c).lower() for c in (await self._show(model)).get("capabilities") or []}
        except Exception:                                # noqa: BLE001
            return set()
        return ({"tools"} if "tools" in raw else set()) | ({"reasoning_control"} if "thinking" in raw else set())

    async def declared_context(self, model: str) -> int | None:
        try:
            info = (await self._show(model)).get("model_info") or {}
            return next((int(v) for k, v in info.items() if str(k).endswith(".context_length") and isinstance(v, (int, float)) and v > 0), None)
        except Exception:                                # noqa: BLE001
            return None

    async def embed(self, texts: list[str], model: str) -> list[list[float]]:
        return (await self._json("POST", "/api/embed", {"model": model, "input": texts}, timeout=60)).get("embeddings") or []

    def build_body(self, messages, model, *, tools=None, schema=None, logprobs_top=None, stream=False, max_tokens=None, num_ctx=None,
                   think=None, **_ignored) -> dict:
        body: dict = {"model": model, "messages": merge_system(messages), "stream": bool(stream), "keep_alive": "5m"}
        opts: dict = {"temperature": 0}
        if max_tokens:
            opts["num_predict"] = int(max_tokens)
        if num_ctx:
            opts["num_ctx"] = int(num_ctx)
        body["options"] = opts
        if tools:
            body["tools"] = tools
        if schema is not None:
            body["format"] = schema
        if logprobs_top:
            body["logprobs"], body["top_logprobs"] = True, int(logprobs_top)
        if think is not None:
            body["think"] = bool(think)
        return body

    async def complete(self, messages, model, *, on_delta=None, cancel: asyncio.Event | None = None, **kw) -> Completion:
        from app.providers import single_model as _sm      # cerrojo de un solo LLM: el adaptador de Ollama también toma el turno de generación

        async def _run() -> Completion:
            body = self.build_body(messages, model, stream=kw.pop("stream", False) or on_delta is not None or cancel is not None, **kw)
            out, lps = Completion(), []
            content, think = [], []
            try:
                async with self._client(kw.get("timeout")) as c:
                    if not body["stream"]:
                        r = await c.post(self.base_url + "/api/chat", json=body)
                        if r.status_code >= 400:
                            raise BackendError("http", f"HTTP {r.status_code}: {_short(r.text)}", r.status_code)
                        chunks = [r.json()]
                        self._fold(chunks[0], content, think, out, lps)
                    else:
                        async with c.stream("POST", self.base_url + "/api/chat", json=body) as r:
                            if r.status_code >= 400:
                                await r.aread()
                                raise BackendError("http", f"HTTP {r.status_code}: {_short(r.text)}", r.status_code)
                            async for line in r.aiter_lines():
                                if cancel is not None and cancel.is_set():
                                    out.interrupted = True
                                    break
                                if not line.strip():
                                    continue
                                try:
                                    d = json.loads(line)
                                except ValueError:
                                    raise BackendError("protocol", "línea de stream no JSON") from None
                                if isinstance(d, dict) and d.get("error"):
                                    raise BackendError("protocol", _short(d["error"]))
                                piece = self._fold(d, content, think, out, lps)
                                if piece:
                                    out.deltas += 1
                                    if on_delta:
                                        on_delta(piece)
            except BackendError:
                raise
            except httpx.TimeoutException as e:
                raise BackendError("timeout", type(e).__name__) from None
            except httpx.HTTPError as e:
                raise BackendError("connect", type(e).__name__) from None
            out.content, out.thinking, out.logprobs = "".join(content), "".join(think), _norm_logprobs(lps)
            return out

        async with _sm.generation_slot(self.base_url, model):
            return await _run()

    @staticmethod
    def _fold(d: dict, content: list, think: list, out: Completion, lps: list) -> str:
        if not isinstance(d, dict):
            return ""
        m = d.get("message") if isinstance(d.get("message"), dict) else {}
        piece = str(m.get("content") or "")
        if piece:
            content.append(piece)
        if m.get("thinking"):
            think.append(str(m["thinking"]))
        for tc in m.get("tool_calls") or []:
            fn = (tc or {}).get("function") or {}
            if fn.get("name"):
                out.tool_calls.append({"name": str(fn["name"]), "arguments": _args(fn.get("arguments"))})
        for src in (d.get("logprobs"), m.get("logprobs")):      # nativa: nivel superior; se tolera también dentro del mensaje
            if isinstance(src, list):
                lps.extend(src)
        if d.get("done"):
            u = {"prompt_tokens": d.get("prompt_eval_count"), "completion_tokens": d.get("eval_count")}
            for k in ("prompt_eval_cached_count", "prompt_eval_duration", "load_duration"):
                if k in d:
                    u[k] = d[k]
            out.usage = {k: v for k, v in u.items() if v is not None}
        return piece

    def make_chat(self, model: str, **kw):
        """Camino del bucle del agente: delega en el OllamaBackend existente (sin duplicar su lógica)."""
        from app.providers.inference_backend import OllamaBackend
        return OllamaBackend(self.base_url, model, **kw).chat


# ── Servidor compatible con OpenAI ───────────────────────────────────────────────────────────────────────────────────────────
class OpenAICompatAdapter(_Base):
    kind = "openai_compat"
    id = "openai_compat"

    def __init__(self, base_url: str, **kw):
        b = base_url.rstrip("/")
        super().__init__(b[:-3] if b.endswith("/v1") else b, **kw)

    async def version(self) -> str:
        for path, pick in (("/version", lambda d: d.get("version")), ("/props", lambda d: (d.get("build_info") or d.get("version")))):
            try:
                v = pick(await self._json("GET", path, timeout=5))
                if v:
                    return _short(v, 60)
            except Exception:                            # noqa: BLE001
                continue
        return "unknown"

    async def list_models(self) -> list[str]:
        d = await self._json("GET", "/v1/models", timeout=10)
        return [str(m.get("id")) for m in (d.get("data") or []) if isinstance(m, dict) and m.get("id")]

    async def declared_caps(self, model: str) -> set[str]:
        return set()                                     # el estándar no declara capacidades: todo sale de sondas (G-04)

    async def declared_context(self, model: str) -> int | None:
        try:
            for m in (await self._json("GET", "/v1/models", timeout=10)).get("data") or []:
                if isinstance(m, dict) and m.get("id") == model:
                    meta = m.get("meta") or {}
                    v = meta.get("n_ctx_train") or m.get("max_model_len") or m.get("context_length")
                    return int(v) if isinstance(v, (int, float)) and v > 0 else None
        except Exception:                                # noqa: BLE001
            pass
        return None

    async def embed(self, texts: list[str], model: str) -> list[list[float]]:
        d = await self._json("POST", "/v1/embeddings", {"model": model, "input": texts}, timeout=60)
        return [x.get("embedding") or [] for x in d.get("data") or [] if isinstance(x, dict)]

    def build_body(self, messages, model, *, tools=None, schema=None, logprobs_top=None, stream=False, max_tokens=None, think=None,
                   **_ignored) -> dict:
        body: dict = {"model": model, "messages": merge_system(messages), "stream": bool(stream), "temperature": 0}
        if max_tokens:
            body["max_tokens"] = int(max_tokens)
        if tools:
            body["tools"] = [t if t.get("type") == "function" else {"type": "function", "function": t.get("function", t)} for t in tools]
        if schema is not None:
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "respuesta", "schema": schema, "strict": True}}
        if logprobs_top:
            body["logprobs"], body["top_logprobs"] = True, int(logprobs_top)
        if think is not None:
            body["chat_template_kwargs"] = {"enable_thinking": bool(think)}
            body["reasoning_effort"] = "medium" if think else "none"
        if stream:
            body["stream_options"] = {"include_usage": True}
        return body

    async def complete(self, messages, model, *, on_delta=None, cancel: asyncio.Event | None = None, **kw) -> Completion:
        body = self.build_body(messages, model, stream=kw.pop("stream", False) or on_delta is not None or cancel is not None, **kw)
        out, lps, content, think, calls = Completion(), [], [], [], {}
        try:
            async with self._client(kw.get("timeout")) as c:
                if not body["stream"]:
                    r = await c.post(self.base_url + "/v1/chat/completions", json=body)
                    if r.status_code >= 400:
                        raise BackendError("http", f"HTTP {r.status_code}: {_short(r.text)}", r.status_code)
                    self._fold(r.json(), False, content, think, calls, lps, out)
                else:
                    async with c.stream("POST", self.base_url + "/v1/chat/completions", json=body) as r:
                        if r.status_code >= 400:
                            await r.aread()
                            raise BackendError("http", f"HTTP {r.status_code}: {_short(r.text)}", r.status_code)
                        async for line in r.aiter_lines():
                            if cancel is not None and cancel.is_set():
                                out.interrupted = True
                                break
                            if not line.startswith("data:"):
                                continue
                            payload = line[5:].strip()
                            if payload == "[DONE]":
                                break
                            try:
                                d = json.loads(payload)
                            except ValueError:
                                raise BackendError("protocol", "evento SSE no JSON") from None
                            piece = self._fold(d, True, content, think, calls, lps, out)
                            if piece:
                                out.deltas += 1
                                if on_delta:
                                    on_delta(piece)
        except BackendError:
            raise
        except httpx.TimeoutException as e:
            raise BackendError("timeout", type(e).__name__) from None
        except httpx.HTTPError as e:
            raise BackendError("connect", type(e).__name__) from None
        out.content, out.thinking, out.logprobs = "".join(content), "".join(think), _norm_logprobs(lps)
        out.tool_calls = [{"name": v["name"], "arguments": _args("".join(v["args"]) if v["stream"] else v["args"])}
                          for _, v in sorted(calls.items()) if v["name"]]
        return out

    @staticmethod
    def _fold(d, streaming: bool, content, think, calls, lps, out: Completion) -> str:
        if not isinstance(d, dict):
            return ""
        u = d.get("usage") if isinstance(d.get("usage"), dict) else None
        if u:
            det = u.get("prompt_tokens_details") if isinstance(u.get("prompt_tokens_details"), dict) else {}
            out.usage = {k: v for k, v in {"prompt_tokens": u.get("prompt_tokens"), "completion_tokens": u.get("completion_tokens"),
                                           "cached_tokens": det.get("cached_tokens")}.items() if v is not None}
        t = d.get("timings") if isinstance(d.get("timings"), dict) else None      # llama-server
        if t and "cache_n" in t:
            out.usage["cached_tokens"] = t.get("cache_n")
            if t.get("prompt_n") is not None:
                out.usage.setdefault("prompt_tokens", int(t.get("prompt_n") or 0) + int(t.get("cache_n") or 0))
        ch = (d.get("choices") or [None])[0]
        if not isinstance(ch, dict):
            return ""
        m = ch.get("delta" if streaming else "message")
        m = m if isinstance(m, dict) else {}
        piece = str(m.get("content") or "")
        if piece:
            content.append(piece)
        r = m.get("reasoning_content") or m.get("reasoning")
        if r:
            think.append(str(r))
        for i, tc in enumerate(m.get("tool_calls") or []):
            fn = (tc or {}).get("function") or {}
            slot = calls.setdefault((tc or {}).get("index", i), {"name": "", "args": [] if streaming else {}, "stream": streaming})
            if fn.get("name"):
                slot["name"] = str(fn["name"])
            if streaming:
                slot["args"].append(str(fn.get("arguments") or ""))
            elif fn.get("arguments") is not None:
                slot["args"] = fn["arguments"]
        lp = ch.get("logprobs")
        if isinstance(lp, dict) and isinstance(lp.get("content"), list):
            lps.extend(lp["content"])
        return piece

    def make_chat(self, model: str, **kw):
        """ChatFn del bucle (sin streaming ni opciones de Ollama): devuelve `ModelReply`."""
        from app.providers.tool_parse import ModelReply

        async def chat(messages: list[dict], opts: dict) -> ModelReply:
            r = await self.complete(messages, model, tools=opts.get("tools"), schema=opts.get("format"), on_delta=opts.get("on_delta"), **kw)
            return ModelReply(content=r.content, tool_calls=r.tool_calls, usage=r.usage)
        return chat


def build(profile) -> "OllamaAdapter | OpenAICompatAdapter":
    """Adaptador para un perfil (backend_profiles.BackendProfile)."""
    cls = OllamaAdapter if profile.kind == "ollama" else OpenAICompatAdapter
    return cls(profile.base_url, backend_id=profile.id, api_key_env=profile.api_key_env)
