"""ADV-DIAG · Cliente de la canalización REAL de Lite para las pruebas de extremo a extremo (baterías «Andromeda»).

Las baterías del modelo hablan directamente con Ollama: miden el modelo. Estas pasan por `POST /api/chat` de Lite, igual que la
interfaz (SSE token a token): prompt de sistema del especialista, enrutador por gama, estilos, presupuesto de contexto, opciones
de inferencia según el equipo. Así se calibra Andromeda, no solo el modelo.

· Siempre en incógnito y sin búsqueda web: no se guarda historial ni memoria, no se usan herramientas MCP ni internet.
· En la app real va por HTTP a 127.0.0.1 con el token de sesión (mide el primer token de verdad). En los tests (sin puerto),
  va en proceso por ASGI (el primer token no es real y se marca).
· No pide el turno de generación: lo pide el propio chat de Lite.
"""
from __future__ import annotations

import json
import time
from urllib.parse import urlsplit


def _parse_sse(lines, t0: float, cancel=None) -> dict:
    content, meta, ttft, err = [], {}, None, None
    for raw in lines:
        if cancel is not None and cancel.is_set():
            return {"http": 499, "error": "cancelado"}
        line = raw.decode("utf-8", "replace").strip() if isinstance(raw, bytes) else raw.strip()
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            break
        try:
            ch = json.loads(data)
        except ValueError:
            continue
        md = ch.get("metadata") or {}
        if ch.get("is_final"):
            meta = md
            if md.get("error"):
                err = ch.get("content") or md.get("error_detail") or "error"
            elif ch.get("content") and not content:
                content.append(ch["content"])                 # respuesta en un solo bloque (camino degradado)
            continue
        if md.get("placeholder"):
            continue                                          # frase de espera del enrutador: no es respuesta
        if ch.get("content"):
            if ttft is None:
                ttft = (time.perf_counter() - t0) * 1000
            content.append(ch["content"])
    total = (time.perf_counter() - t0) * 1000
    if err:
        return {"http": 500, "error": str(err)[:300], "meta": meta}
    use = meta.get("usage") or {}
    return {"http": 200, "text": "".join(content), "ttft_ms": ttft, "total_ms": total, "meta": meta,
            "gen_tokens": use.get("eval_count"), "prompt_tokens": use.get("prompt_eval_count")}


class LiteChat:
    """`base`: URL de Lite tal como llegó la petición que lanzó la prueba (http://127.0.0.1:PUERTO). `token`: sesión de Lite.
    `app` + `loop`: camino en proceso para cuando no hay puerto real (tests)."""

    def __init__(self, base: str | None, token: str, app=None, loop=None, timeout: float = 300.0) -> None:
        self.base, self.token, self.app, self.loop, self.timeout = base, token, app, loop, timeout

    def _http_ok(self) -> bool:
        if not self.base:
            return False
        u = urlsplit(self.base)
        return u.hostname in ("127.0.0.1", "localhost", "::1") and bool(u.port)

    def body(self, prompt: str, *, model: str | None, history: list[dict] | None = None, **extra) -> dict:
        b = {"prompt": prompt, "stream": True, "incognito": True, "web_search": False, "memory_mode": "temporary",
             "conversation_history": history or [], "app_mode": "chat"}
        if model:
            b["force_model"] = model
        b.update({k: v for k, v in extra.items() if v is not None})
        return b

    def chat(self, prompt: str, *, model: str | None, history=None, cancel=None, **extra) -> dict:
        body = self.body(prompt, model=model, history=history, **extra)
        if self._http_ok():
            try:
                return self._via_http(body, cancel)
            except ConnectionRefusedError:
                if self.app is None or self.loop is None:
                    raise                                   # sin camino en proceso: que el banco lo registre como error
                self.base = None                            # nadie escucha en ese puerto (p. ej. tests): en proceso
        if self.app is not None and self.loop is not None:
            return self._via_asgi(body, cancel)
        return {"http": 0, "error": "no se puede llegar a la API de Lite desde el banco"}

    def _via_http(self, body: dict, cancel) -> dict:
        import httpx

        from app.security.netpolicy import guarded_sync_client
        t0 = time.perf_counter()
        try:
            with guarded_sync_client("advdiag-lite", timeout=httpx.Timeout(self.timeout, connect=5.0)) as cl, \
                    cl.stream("POST", f"{self.base}/api/chat", json=body,
                              headers={"x-andromeda-token": self.token, "Accept": "text/event-stream"}) as r:
                if r.status_code != 200:
                    return {"http": r.status_code, "error": r.read()[:300].decode("utf-8", "replace") or f"HTTP {r.status_code}"}
                res = _parse_sse(r.iter_lines(), t0, cancel)
                res["ttft_real"] = True
                return res
        except httpx.ConnectError as e:
            raise ConnectionRefusedError(str(e)) from e

    def _via_asgi(self, body: dict, cancel) -> dict:
        import asyncio

        import httpx

        async def run():
            t0 = time.perf_counter()
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://127.0.0.1") as cl:
                r = await cl.post("/api/chat", json=body, headers={"x-andromeda-token": self.token}, timeout=self.timeout)
                if r.status_code != 200:
                    return {"http": r.status_code, "error": r.text[:300]}
                res = _parse_sse(r.text.splitlines(), t0, cancel)
                res["ttft_real"] = False                    # ASGI en proceso devuelve el cuerpo entero: el primer token no es real
                return res
        return asyncio.run_coroutine_threadsafe(run(), self.loop).result(self.timeout + 30)
