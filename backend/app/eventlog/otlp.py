"""Exportación OTLP/HTTP (JSON) opt-in con convenciones OpenTelemetry GenAI (Fase 17.2). APAGADA por defecto.

- Solo si `ANDROMEDA_OTLP_ENDPOINT` está definido (p. ej. http://127.0.0.1:4318). Sin él no se hace ninguna conexión.
- Nunca en incógnito. Sin contenido: ni prompts, ni resultados, ni rutas; solo nombres de herramienta, resultado ok/fallo, duración y recuentos.
- Sin dependencias nuevas (OTLP admite JSON sobre HTTP). Las convenciones GenAI siguen en estado «Development»: se fija la versión usada abajo.
- No se empaqueta ningún visor (Langfuse, MIT, o similar: ver docs/MONITOREO.md). No Phoenix (Elastic License 2.0)."""
from __future__ import annotations

import hashlib
import os
import time

GENAI_CONVENTIONS = "gen_ai (OpenTelemetry semantic conventions, Development, leídas en oct-2026)"
SERVICE = "andromeda-lite"


def endpoint() -> str:
    v = os.environ.get("ANDROMEDA_OTLP_ENDPOINT", "").strip().rstrip("/")
    return v if v.startswith(("http://", "https://")) else ""


def enabled(incognito: bool = False) -> bool:
    return bool(endpoint()) and not incognito


def _id(seed: str, n: int) -> str:
    return hashlib.sha256(seed.encode()).hexdigest()[:n]          # identificadores deterministas, no criptográficos


def _attr(k: str, v) -> dict:
    if isinstance(v, bool):
        return {"key": k, "value": {"boolValue": v}}
    if isinstance(v, int):
        return {"key": k, "value": {"intValue": str(v)}}
    if isinstance(v, float):
        return {"key": k, "value": {"doubleValue": v}}
    return {"key": k, "value": {"stringValue": str(v)}}


def build_payload(session_id: str, run_id: str, events: list[dict], model: str = "") -> dict:
    """Un span padre `invoke_agent` con un hijo `execute_tool <nombre>` por herramienta. Sin contenido."""
    evs = [e for e in events if (e.get("run_id") or "") == (run_id or "")] or list(events)
    t0 = min((e.get("ts") or time.time() for e in evs), default=time.time())
    t1 = max((e.get("ts") or t0 for e in evs), default=t0)
    ns = lambda s: str(int(s * 1e9))                                  # noqa: E731
    trace = _id(f"{session_id}/{run_id}", 32)
    parent = _id(f"{trace}/agent", 16)
    done = next((e["payload"] for e in evs if e.get("type") == "state_change" and (e.get("payload") or {}).get("state") == "done"), {})
    stop = next((e["payload"].get("reason") for e in evs if e.get("type") == "state_change" and (e.get("payload") or {}).get("state") == "stopped"), None)
    spans = [{"traceId": trace, "spanId": parent, "name": "invoke_agent andromeda", "kind": 1,
              "startTimeUnixNano": ns(t0), "endTimeUnixNano": ns(t1),
              "attributes": [_attr("gen_ai.operation.name", "invoke_agent"), _attr("gen_ai.provider.name", "ollama"), _attr("gen_ai.agent.name", "andromeda"),
                             _attr("gen_ai.conversation.id", session_id), _attr("gen_ai.request.model", model or "unknown"),
                             _attr("andromeda.rounds", int(done.get("rounds") or 0)), _attr("andromeda.malformed_calls", int(done.get("malformed") or 0)),
                             *([_attr("gen_ai.response.finish_reasons", stop)] if stop else [])]}]
    for i, e in enumerate(x for x in evs if x.get("type") == "tool_call_finished"):
        p = e.get("payload") or {}
        end = e.get("ts") or t1
        start = end - (float(p.get("ms") or 0) / 1000.0)
        spans.append({"traceId": trace, "spanId": _id(f"{trace}/{i}", 16), "parentSpanId": parent, "name": f"execute_tool {p.get('name', '?')}", "kind": 1,
                      "startTimeUnixNano": ns(start), "endTimeUnixNano": ns(end),
                      "status": {"code": 1 if p.get("ok") else 2},
                      "attributes": [_attr("gen_ai.operation.name", "execute_tool"), _attr("gen_ai.tool.name", str(p.get("name", "?"))),
                                     _attr("andromeda.cached", bool(p.get("cached")))]})
    return {"resourceSpans": [{"resource": {"attributes": [_attr("service.name", SERVICE)]},
                               "scopeSpans": [{"scope": {"name": "andromeda.genai", "version": "1"}, "spans": spans}]}]}


async def export_run(log, session_id: str, run_id: str, model: str = "", incognito: bool = False, client=None) -> bool:
    """Envía el rastro de una ejecución. Devuelve False si está apagado, es incógnito o falla (nunca lanza: exportar no tumba una tarea)."""
    if not enabled(incognito):
        return False
    try:
        import httpx
        log.flush()
        payload = build_payload(session_id, run_id, log.events(session_id, limit=5000), model)
        c = client or httpx.AsyncClient(timeout=5.0, trust_env=False)
        try:
            r = await c.post(endpoint() + "/v1/traces", json=payload)
            return r.status_code < 300
        finally:
            if client is None:
                await c.aclose()
    except Exception:                                                 # noqa: BLE001
        return False
