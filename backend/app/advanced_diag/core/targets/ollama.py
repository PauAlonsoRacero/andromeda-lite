"""targets/ollama.py — cliente mínimo de Ollama (stdlib). Solo las rutas documentadas: /api/tags, /api/ps, /api/generate (stream), /api/embed.

Todo se mide con el reloj monotónico del propio Dev. Ollama no se modifica: la descarga de un modelo propio es una petición `keep_alive: 0`.
"""
from __future__ import annotations

import http.client
import json
import socket
import threading

from app.ollama_resolver import OLLAMA_PORT, ollama_url
import time

from .. import net_guard

EMBED_HINTS = ("embed", "bge", "e5", "minilm", "gte", "arctic-embed", "nomic", "mxbai", "snowflake")


def _ns() -> int:
    return time.perf_counter_ns()


class OllamaError(Exception):
    pass


class Ollama:
    def __init__(self, base_url: str = "", timeout: float = 120.0):
        base_url = base_url or ollama_url()
        canon = net_guard.parse_loopback_http_url(base_url, OLLAMA_PORT)       # no client can be built for a non-loopback host
        self.host, self.port = net_guard.split_host_port(canon)
        self.timeout = timeout
        self.base_url = canon

    def _conn(self, timeout: float | None = None) -> http.client.HTTPConnection:
        return http.client.HTTPConnection(self.host, self.port, timeout=timeout or self.timeout)

    def _json(self, method: str, path: str, body: dict | None = None, timeout: float | None = None) -> dict:
        c = self._conn(timeout)
        try:
            c.request(method, path, json.dumps(body) if body is not None else None, {"Content-Type": "application/json"})
            r = c.getresponse()
            raw = r.read()
            if r.status != 200:
                raise OllamaError(f"{path} → HTTP {r.status}: {raw[:160].decode('utf-8', 'replace')}")
            return json.loads(raw or b"{}")
        except (OSError, http.client.HTTPException) as e:
            raise OllamaError(f"{path}: {type(e).__name__}: {e}") from e
        finally:
            c.close()

    def version(self) -> str | None:
        try:
            return self._json("GET", "/api/version", timeout=3).get("version")
        except OllamaError:
            return None

    def tags(self) -> list[dict]:
        return self._json("GET", "/api/tags", timeout=5).get("models", [])

    def ps(self) -> list[dict]:
        return self._json("GET", "/api/ps", timeout=3).get("models", [])

    def models(self) -> dict:
        """Modelos instalados separados en LLM y embeddings (heurística por nombre/familia; la persona puede corregirla en el asistente)."""
        out = {"llm": [], "embed": []}
        for m in self.tags():
            name = m.get("name") or m.get("model") or ""
            det = m.get("details") or {}
            fam = " ".join(det.get("families") or []) + " " + (det.get("family") or "")
            is_embed = any(h in name.lower() for h in EMBED_HINTS) or "bert" in fam.lower()
            out["embed" if is_embed else "llm"].append({"name": name, "size": m.get("size"), "params": det.get("parameter_size"), "quant": det.get("quantization_level"),
                                                         "family": det.get("family")})
        return out

    def embed(self, model: str, inputs: list[str]) -> dict:
        t0 = _ns()
        d = self._json("POST", "/api/embed", {"model": model, "input": inputs})
        ms = (_ns() - t0) / 1e6
        embs = d.get("embeddings") or []
        return {"embeddings": embs, "ms": ms, "load_ms": (d.get("load_duration") or 0) / 1e6}

