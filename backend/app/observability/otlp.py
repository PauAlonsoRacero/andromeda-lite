"""observability/otlp.py — exportador OTLP/HTTP (JSON) opcional (P41). Por defecto DESACTIVADO.

Solo envía si ANDROMEDA_OTLP_ENDPOINT está definido (p. ej. http://127.0.0.1:6006 de Phoenix en local). En incógnito no
se envía nada. El contenido de prompts/respuestas solo con ANDROMEDA_OTLP_CONTENT=1. Con «Sin red» solo se permiten
endpoints locales. Nombres según las convenciones OTel GenAI: invoke_agent, chat, execute_tool, retrieval; atributos
gen_ai.operation.name, gen_ai.request.model, gen_ai.usage.input_tokens/output_tokens, gen_ai.tool.name.
"""
from __future__ import annotations

import os
import secrets
import time
from urllib.parse import urlparse

OPS = ("invoke_agent", "chat", "execute_tool", "retrieval")


def endpoint() -> str | None:
    e = (os.environ.get("ANDROMEDA_OTLP_ENDPOINT") or "").strip().rstrip("/")
    return e or None


def _local(url: str) -> bool:
    return (urlparse(url).hostname or "") in ("127.0.0.1", "localhost", "::1")


def build_span(op: str, *, model: str = "", input_tokens: int | None = None, output_tokens: int | None = None,
               tool: str = "", start_ns: int | None = None, end_ns: int | None = None, content: dict | None = None,
               trace_id: str | None = None) -> dict:
    if op not in OPS:
        raise ValueError(f"operación OTel GenAI desconocida: {op}")
    attrs = [{"key": "gen_ai.operation.name", "value": {"stringValue": op}}, {"key": "gen_ai.provider.name", "value": {"stringValue": "ollama"}}]
    if model:
        attrs.append({"key": "gen_ai.request.model", "value": {"stringValue": model}})
    if input_tokens is not None:
        attrs.append({"key": "gen_ai.usage.input_tokens", "value": {"intValue": str(int(input_tokens))}})
    if output_tokens is not None:
        attrs.append({"key": "gen_ai.usage.output_tokens", "value": {"intValue": str(int(output_tokens))}})
    if tool:
        attrs.append({"key": "gen_ai.tool.name", "value": {"stringValue": tool}})
    if content and os.environ.get("ANDROMEDA_OTLP_CONTENT") == "1":
        from app.security.credentials import scrub
        for k, v in content.items():
            attrs.append({"key": f"gen_ai.{k}", "value": {"stringValue": scrub(str(v))[:4000]}})
    now = time.time_ns()
    return {"traceId": trace_id or secrets.token_hex(16), "spanId": secrets.token_hex(8),
            "name": f"{op} {model or tool}".strip(), "kind": 3 if op in ("chat", "retrieval") else 1,
            "startTimeUnixNano": str(start_ns or now), "endTimeUnixNano": str(end_ns or now), "attributes": attrs}


def payload(spans: list[dict]) -> dict:
    return {"resourceSpans": [{"resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "andromeda-lite"}}]},
                               "scopeSpans": [{"scope": {"name": "andromeda", "version": "1.2"}, "spans": spans}]}]}


def export(spans: list[dict], *, incognito: bool = False, post=None, offline: bool | None = None) -> bool:
    """True si se envió. Nunca lanza: la observabilidad no rompe la app."""
    ep = endpoint()
    if not ep or incognito or not spans:
        return False
    if offline is None:
        try:
            from app.security.netpolicy import policy as net
            offline = bool(net.offline())                   # AUDIT-6: `policy` es una instancia y `offline` un método; antes `net()`
        except Exception:                                   # noqa: BLE001  lanzaba TypeError y «Sin red» nunca se respetaba
            offline = True                                  # si no se puede saber, se asume SIN red (falla cerrado, no abierto)
    if offline and not _local(ep):
        return False
    try:
        if post is None:
            import httpx
            post = lambda url, json: httpx.post(url, json=json, timeout=5)   # noqa: E731
        r = post(f"{ep}/v1/traces", json=payload(spans))
        return getattr(r, "status_code", 200) < 400
    except Exception:                                       # noqa: BLE001
        return False
