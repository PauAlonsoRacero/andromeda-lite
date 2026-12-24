"""tracing.py — la «caja negra» del servidor: registra TODO lo que pasa, no solo el agente.

  · RequestTrace: middleware ASGI. Cada petición HTTP (método, ruta, estado, ms, cuerpo recortado, error con traceback).
  · instrument_httpx(): cada llamada saliente (Ollama, buscadores, MCP…) con su duración y, sobre todo, sus FALLOS DE CONEXIÓN.
  · LogBridge: todo `logger.warning/error` (y los `andromeda.*` informativos) de cualquier módulo entra en la consola.
  · watchers(): bucle de eventos (retrasos = app lenta), CPU/RAM y cambios en los modelos que Ollama tiene cargados.

Todo va a `observability.diagnostics` (memoria + archivo JSONL). Nunca rompe la petición: cualquier fallo aquí se ignora.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import traceback

from app.observability import diagnostics as diag

_SECRET_WORDS = r"token|secret|password|passwd|api_?key|authorization|license|credential|cookie"
# JSON: `"…token…": "x"` y también `"value"` (PUT de claves: {"key": "X", "value": "secreto"}) — SEC-09 (G-024).
_SECRET_KEYS = re.compile(r'("(?:[^"]*(?:' + _SECRET_WORDS + r')[^"]*|value)"\s*:\s*)"(?:[^"\\]|\\.)*"', re.I)
# Formularios urlencoded y consultas: `password=x&…`, `?token=x` — SEC-09 (G-024/G-068).
_SECRET_PAIRS = re.compile(r'((?:^|[&?;])[^=&;]*(?:' + _SECRET_WORDS + r'|value)[^=&;]*=)[^&;]*', re.I)
# Rutas cuyo cuerpo NUNCA se registra, ni redactado: claves de conectores, cuenta local y nube, credenciales.
_NEVER_BODY = re.compile(r"^/api/(mcp/keys|mcp/servers/[^/]+/keys|auth/|cloud/|credentials|secrets|accounts)")


def _redact_pairs(text: str) -> str:
    return _SECRET_PAIRS.sub(r"\1…", text)


def _scrub_live(text: str) -> str:
    try:
        from app.security.credentials import scrub
        return scrub(text)
    except Exception:                                           # noqa: BLE001
        return text
_QUIET = re.compile(r"^/(assets/|favicon|api/diagnostics|docs|openapi|static/)")
_POLL = re.compile(r"^/api/(agent/(jobs|session)|chat/jobs|session/|events|system|hardware|health|progress|uistate|models/(ollama|active|warm-status)|metrics/query)")
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[0-9a-f]{12,32}")
_BODY_MAX = 3000
_last_poll: dict[str, float] = {}
_skipped: dict[str, int] = {}
_last_out: dict[str, float] = {}


def nivel_red(url: str, path: str, *, esperado: bool) -> str:
    """Nivel de un fallo de red/5xx: «error», salvo mientras Andromeda espera a Ollama al arrancar.

    En esa espera, no poder conectar con Ollama (o que /api/health diga 503) es lo esperado y no debe
    verse como un error rojo en el registro.
    """
    try:
        from app.ollama_resolver import is_ollama_url, is_waiting
        if is_waiting() and (is_ollama_url(url) or (path or "").startswith("/api/health")):
            return "info"
    except Exception:                                         # noqa: BLE001
        pass
    return "error"


def _clip_body(raw: bytes, ctype: str, path: str = "") -> str:
    if not raw:
        return ""
    if path and _NEVER_BODY.match(path):
        return f"<cuerpo omitido · {len(raw)} B>"
    if "x-www-form" in ctype:
        return _scrub_live(_redact_pairs(raw[:_BODY_MAX].decode("utf-8", "replace")))
    if "json" in ctype or "text" in ctype:
        t = raw[:_BODY_MAX].decode("utf-8", "replace")
        return _scrub_live(_SECRET_KEYS.sub(r'\1"…"', t))
    return f"<{ctype or 'binario'} · {len(raw)} B>"


class RequestTrace:
    """Middleware ASGI puro (no rompe el streaming): mide y anota cada petición."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or not diag.is_enabled():
            return await self.app(scope, receive, send)
        path = scope.get("path", "")
        method = scope.get("method", "GET")
        quiet = bool(_QUIET.match(path))
        if not quiet and method == "GET" and _POLL.match(path):         # sondeos frecuentes: 1 de cada 5 s por ruta
            now = time.monotonic()
            key = _UUID.sub(":id", path)
            if now - _last_poll.get(key, 0) < 5:
                _skipped[key] = _skipped.get(key, 0) + 1
                quiet = True
            else:
                _last_poll[key] = now
                if _skipped.get(key):
                    diag.log("http", f"(sondeo) {key}: {_skipped.pop(key)} peticiones iguales omitidas en los últimos 5 s")
        t0 = time.perf_counter()
        status = {"code": 0, "bytes": 0, "ttfb": None}
        body = bytearray()
        headers = {k.decode("latin1").lower(): v.decode("latin1") for k, v in scope.get("headers", [])}

        async def rx():
            msg = await receive()
            if msg.get("type") == "http.request" and len(body) < _BODY_MAX:
                body.extend(msg.get("body", b"")[: _BODY_MAX - len(body)])
            return msg

        async def tx(msg):
            if msg.get("type") == "http.response.start":
                status["code"] = msg.get("status", 0)
                status["ttfb"] = (time.perf_counter() - t0) * 1000
            elif msg.get("type") == "http.response.body":
                status["bytes"] += len(msg.get("body", b""))
            await send(msg)

        try:
            await self.app(scope, rx, tx)
        except BaseException as exc:                              # noqa: BLE001
            if not quiet or not isinstance(exc, asyncio.CancelledError):
                diag.log("http", f"{method} {path} → EXCEPCIÓN {type(exc).__name__}", detail=traceback.format_exc(),
                         duration_ms=(time.perf_counter() - t0) * 1000, level="error",
                         data={"consulta": _scrub_live(_redact_pairs(scope.get("query_string", b"").decode("latin1")))[:300]})
            raise
        finally:
            try:
                ms = (time.perf_counter() - t0) * 1000
                code = status["code"]
                if not quiet or code >= 400:
                    lvl = nivel_red("", path, esperado=False) if code >= 500 else "warn" if code >= 400 or ms > 5000 else "info"
                    data = {"estado": code, "bytes": status["bytes"], "primer_byte_ms": round(status["ttfb"], 1) if status["ttfb"] is not None else None}
                    qs = scope.get("query_string", b"").decode("latin1")
                    if qs:
                        data["consulta"] = _scrub_live(_redact_pairs(qs))[:300]
                    det = _clip_body(bytes(body), headers.get("content-type", ""), path) if method in ("POST", "PUT", "PATCH", "DELETE") else ""
                    if re.search(rb'"incognito"\s*:\s*true', bytes(body)):          # A1: ni el cuerpo de la petición de un chat en incógnito
                        det = ""
                    diag.log("http", f"{method} {path} → {code}", detail=det, duration_ms=ms, level=lvl, data=data, private=True)
            except Exception:                                     # noqa: BLE001
                pass


# ── llamadas salientes ────────────────────────────────────────────────────────
def instrument_httpx() -> None:
    import httpx
    cls = httpx.AsyncClient
    if not isinstance(cls, type) or not hasattr(cls, "send") or getattr(cls.send, "__traced__", False):
        return
    orig = cls.send

    async def send(self, request, *a, **kw):
        t0 = time.perf_counter()
        url = str(request.url).split("?", 1)[0].split("#", 1)[0]       # SA5-02: la consulta (búsquedas, claves en la URL) no se registra
        host = request.url.host or ""
        path = request.url.path
        extra: dict = {}
        if path.rsplit("/", 1)[-1] in ("chat", "generate", "embed", "embeddings", "show", "pull"):
            try:
                j = json.loads(request.content or b"{}")
                extra = {"modelo": j.get("model"), "keep_alive": j.get("keep_alive"), "mensajes": len(j.get("messages") or []) or None,
                         "num_ctx": (j.get("options") or {}).get("num_ctx"), "think": j.get("think"), "stream": j.get("stream"),
                         "herramientas": len(j.get("tools") or []) or None}
                extra = {k: v for k, v in extra.items() if v is not None}
            except Exception:                                     # noqa: BLE001
                pass
        try:
            resp = await orig(self, request, *a, **kw)
        except BaseException as exc:                              # noqa: BLE001
            if not isinstance(exc, asyncio.CancelledError):
                diag.log("red", f"{request.method} {host}{path} FALLÓ: {type(exc).__name__}", detail=f"{exc}\n{url}",
                         duration_ms=(time.perf_counter() - t0) * 1000, level=nivel_red(url, path, esperado=True),
                         data={**extra, "url": url})
            raise
        try:
            ms = (time.perf_counter() - t0) * 1000
            lvl = nivel_red(url, path, esperado=False) if resp.status_code >= 500 else "warn" if resp.status_code >= 400 or ms > 20000 else "info"
            ruido = request.method == "GET" and resp.status_code == 200 and path.endswith(("/api/ps", "/api/tags", "/api/version"))
            if ruido:                                                         # sondeos a Ollama: uno cada 10 s basta
                ahora = time.monotonic()
                ruido = ahora - _last_out.get(path, 0) < 10
                if not ruido:
                    _last_out[path] = ahora
            if not ruido and not (path.endswith("/api/ps") and resp.status_code == 200):
                diag.log("red", f"{request.method} {host}{path} → {resp.status_code}", duration_ms=ms, level=lvl,
                         data={**extra, "nota": "tiempo hasta recibir cabeceras (con stream, la respuesta sigue llegando)"} if extra else {})
        except Exception:                                         # noqa: BLE001
            pass
        return resp

    send.__traced__ = True
    cls.send = send


# ── logging de Python → consola ───────────────────────────────────────────────
class LogBridge(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        try:
            if record.name.startswith(("uvicorn.access", "httpx", "httpcore", "andromeda.diagnostics")):
                return
            if record.levelno < logging.WARNING and not record.name.startswith("andromeda"):
                return
            lvl = "error" if record.levelno >= logging.ERROR else "warn" if record.levelno >= logging.WARNING else "info"
            det = self.format(record) if record.exc_info else ""
            diag.log("log", f"{record.name}: {record.getMessage()}"[:600], detail=det, level=lvl)
        except Exception:                                         # noqa: BLE001
            pass


def install_log_bridge() -> None:
    root = logging.getLogger()
    if any(isinstance(h, LogBridge) for h in root.handlers):
        return
    h = LogBridge(level=logging.INFO)
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root.addHandler(h)
    if root.level == logging.NOTSET or root.level > logging.INFO:
        root.setLevel(logging.INFO)


# ── vigilantes ────────────────────────────────────────────────────────────────
async def _loop_lag(period: float = 0.5, warn_s: float = 0.4) -> None:
    last = time.perf_counter()
    while True:
        await asyncio.sleep(period)
        now = time.perf_counter()
        lag = now - last - period
        last = now
        if lag > warn_s:
            diag.log("rendimiento", f"el servidor se quedó bloqueado {lag:.1f} s (bucle de eventos)", level="warn", data={"retraso_s": round(lag, 2)})


async def _resources(load_models, every: float = 30.0) -> None:
    prev: tuple = ()
    while True:
        try:
            cur = await load_models()
            names = tuple(sorted(m["nombre"] for m in cur["llms"] + cur["embeddings"]))
            if names != prev:
                diag.log("modelos", f"modelos en memoria de Ollama: {list(names) or 'ninguno'}", level="warn" if len(cur["llms"]) > 1 else "info",
                         data={"llms": cur["llms"], "embeddings": cur["embeddings"]})
                prev = names
            try:
                import psutil
                vm = psutil.virtual_memory()
                diag.log("rendimiento", "recursos", data={"cpu_pct": psutil.cpu_percent(interval=None), "ram_pct": vm.percent,
                                                         "ram_libre_gb": round(vm.available / 1e9, 2),
                                                         "swap_pct": psutil.swap_memory().percent})
            except Exception:                                     # noqa: BLE001
                pass
        except asyncio.CancelledError:
            raise
        except Exception:                                         # noqa: BLE001
            pass
        await asyncio.sleep(every)


# ── localizar quién bloquea el bucle (G7) ────────────────────────────────────
# `_loop_lag` solo dice CUÁNTO se bloqueó el bucle, cuando ya pasó. Este vigilante corre en un hilo
# aparte y, si el bucle lleva más de `_BLOQUEO_S` sin latir, fotografía la pila del hilo del bucle
# MIENTRAS está bloqueado: esa pila señala la función exacta. No cambia el comportamiento de la app.
_LATIDO_S = 0.1
_BLOQUEO_S = 0.3
_PILA_LINEAS = 14
_watchdog: "_LoopWatchdog | None" = None


class _LoopWatchdog:
    def __init__(self, loop: asyncio.AbstractEventLoop, thread_id: int) -> None:
        import threading
        self.loop, self.thread_id = loop, thread_id
        self.beat = time.perf_counter()
        self.reported_beat = -1.0
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, name="loop-watchdog", daemon=True)

    def _tick(self) -> None:
        self.beat = time.perf_counter()
        if not self.stop.is_set() and not self.loop.is_closed():
            self.loop.call_later(_LATIDO_S, self._tick)

    def _run(self) -> None:
        import sys
        while not self.stop.wait(_LATIDO_S):
            if self.loop.is_closed():
                return                                            # el bucle terminó: el hilo también
            if not self.loop.is_running():
                self.beat = time.perf_counter()                   # bucle parado (no bloqueado): nada que vigilar
                continue
            beat = self.beat
            parado = time.perf_counter() - beat
            if parado > _BLOQUEO_S and beat != self.reported_beat:
                self.reported_beat = beat
                frame = sys._current_frames().get(self.thread_id)
                if frame is None:
                    continue
                pila = "".join(traceback.format_stack(frame)[-_PILA_LINEAS:])
                diag.log("rendimiento", f"bucle de eventos bloqueado >{_BLOQUEO_S:.1f} s: esto es lo que estaba ejecutando",
                         detail=pila, level="warn", data={"parado_s": round(parado, 2)})


def start_loop_watchdog() -> None:
    """Arranca (una sola vez) el vigilante de bloqueos. Debe llamarse desde el hilo del bucle."""
    global _watchdog
    import threading
    if _watchdog is not None:
        if not _watchdog.loop.is_closed():
            return
        _watchdog.stop.set()                                      # quedó de un bucle anterior ya cerrado
    wd = _LoopWatchdog(asyncio.get_running_loop(), threading.get_ident())
    _watchdog = wd
    wd.loop.call_soon(wd._tick)
    wd.thread.start()


def stop_loop_watchdog() -> None:
    global _watchdog
    if _watchdog is not None:
        _watchdog.stop.set()
        _watchdog = None


def start_watchers(load_models) -> list[asyncio.Task]:
    loop = asyncio.get_running_loop()
    try:
        start_loop_watchdog()
    except Exception as exc:                                  # noqa: BLE001 — es solo diagnóstico
        logging.getLogger("andromeda.trace").debug("vigilante de bloqueos no iniciado: %s", exc)
    return [loop.create_task(_loop_lag()), loop.create_task(_resources(load_models))]


def install(app, base_url: str = "") -> None:
    """Se llama una vez al crear la app (middleware, httpx, logging). Los vigilantes se arrancan en el lifespan."""
    if os.environ.get("ANDROMEDA_TRACE", "1").strip().lower() in ("0", "false", "off", "no"):
        return
    app.add_middleware(RequestTrace)
    instrument_httpx()
    install_log_bridge()
