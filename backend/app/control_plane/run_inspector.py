"""core/runs/inspector.py — inspector de ejecución y política efectiva (P70).

Una vista SANITIZADA de la autoridad real de una ejecución, distinta de la configuración deseada:
  - las capacidades salen de `permissions.decide()` (el mismo resolver que autoriza), sin guard ni consumo de
    aprobaciones: preguntar al inspector nunca concede nada;
  - cada capacidad: permitido | pendiente (requiere aprobación) | bloqueado | desconocido, con un `motivo` estable;
  - lo que no se puede observar es «desconocido», jamás «permitido» (p. ej. sandbox pedido y no disponible → bloqueado);
  - `policy_revision` = sha256 de la política efectiva: el run guarda cada revisión nueva SIN reescribir las anteriores;
  - fuera: secretos (redact), prompts internos, razonamiento privado y valores de credenciales (solo la referencia opaca).
DTO versionado: `schema_version` = 1.
"""
from __future__ import annotations

import hashlib
import json
import time

from app.core.runs.events import PRIVADO, redact

SCHEMA_VERSION = 1
CLASES = {"read": "read_file", "write_new": "write_file", "modify": "edit_file", "delete": "delete_file",
          "exec": "run_command", "network": "fetch_url"}
_ESTADO = {"allow": "permitido", "ask": "pendiente", "deny": "bloqueado"}


def policy_revision(pol) -> str:
    decl = getattr(pol, "decl", None)
    d = {"sandbox": getattr(pol.sandbox, "value", str(pol.sandbox)), "approval": getattr(pol.approval, "value", str(pol.approval)),
         "network": getattr(pol.network, "value", str(pol.network)), "domains": sorted(pol.allowed_domains or ()),
         "deny": sorted(pol.deny or ()), "decl": [repr(getattr(decl, "rules", None)), getattr(decl, "default", None),
                                                  getattr(decl, "error", None)] if decl is not None else None}
    return hashlib.sha256(json.dumps(d, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _sandbox_estado(requested: str, info) -> dict:
    if info is None:
        return {"estado": "desconocido", "motivo": "sandbox.no_observado", "requested": requested}
    from app.execution.isolation import contract
    d = {"requested": requested, "kind": info.kind, "writes": info.writes, "network_blocked": info.network_blocked,
         "isolated": contract(info.kind)["isolated"]}                               # P72: unshare/Job no cuentan como aislados
    if requested == "required" and not info.available:
        return {**d, "estado": "bloqueado", "motivo": "sandbox.pedido_no_disponible"}
    if not info.available:
        return {**d, "estado": "permitido", "motivo": "sandbox.host_sin_aislamiento"}       # corre en el anfitrión: se dice
    return {**d, "estado": "permitido", "motivo": f"sandbox.{info.kind}"}


def snapshot(policy, *, run_id: str | None = None, model: str | None = None, account_ref: str | None = None,
             roots: list[str] | None = None, sandbox_requested: str = "auto", sandbox_info=None, budgets: dict | None = None,
             incognito: bool = False, tools: list[str] | None = None, pending: list[dict] | None = None,
             policy_error: str | None = None, clock=time.time) -> dict:
    """DTO v1. `policy=None` (no se pudo resolver) → todo «desconocido»; nunca se rellena con permisos supuestos."""
    from app.security.permissions import ToolCall, decide
    caps = {}
    sb = _sandbox_estado(sandbox_requested, sandbox_info)
    for cls, tool in CLASES.items():
        if policy is None:
            caps[cls] = {"estado": "desconocido", "motivo": "politica.no_resuelta"}
            continue
        try:
            dec = decide(ToolCall("model", tool, {}, risk=cls), policy)
            caps[cls] = {"estado": _ESTADO.get(dec.kind, "desconocido"), "motivo": dec.reason[:160]}
        except Exception:                                      # noqa: BLE001 — si el resolver falla, no se inventa
            caps[cls] = {"estado": "desconocido", "motivo": "politica.error_resolver"}
    if sb["estado"] == "bloqueado" and caps["exec"]["estado"] != "bloqueado":
        caps["exec"] = {"estado": "bloqueado", "motivo": "sandbox.pedido_no_disponible"}
    herramientas = {}
    for t in tools or []:
        if policy is None:
            herramientas[t] = {"estado": "desconocido", "motivo": "politica.no_resuelta"}
            continue
        try:
            dec = decide(ToolCall("model", t, {}), policy)
            herramientas[t] = {"estado": _ESTADO.get(dec.kind, "desconocido"), "motivo": dec.reason[:160]}
        except Exception:                                      # noqa: BLE001
            herramientas[t] = {"estado": "desconocido", "motivo": "politica.error_resolver"}
    dto = {
        "schema_version": SCHEMA_VERSION, "run_id": run_id, "ts": clock(),
        "policy_revision": policy_revision(policy) if policy is not None else None,
        "policy_error": policy_error or (getattr(getattr(policy, "decl", None), "error", None) if policy is not None else None),
        "model": model, "account_ref": account_ref,                    # referencia opaca (P71), nunca el valor
        "roots": list(roots or []),
        "network": {"mode": getattr(getattr(policy, "network", None), "value", None) if policy is not None else None,
                    "domains": list(getattr(policy, "allowed_domains", ()) or ())},
        "sandbox": sb, "capabilities": caps, "tools": herramientas,
        "approvals_pending": [{"tool": p.get("tool"), "risk": p.get("risk")} for p in (pending or [])],
        "budgets": dict(budgets or {}),
        "persistence": "no se guarda (incógnito)" if incognito else "se guarda en este equipo",
    }
    return sanitize(dto)


def sanitize(d):
    """redact() de eventos + fuera claves privadas y prompts internos, en profundidad."""
    if isinstance(d, dict):
        return {k: sanitize(v) for k, v in d.items() if k not in PRIVADO and k not in ("system_prompt", "prompt", "secret", "value")}
    if isinstance(d, list):
        return [sanitize(x) for x in d]
    return redact(d) if isinstance(d, str) else d


def diff(prev: dict | None, cur: dict) -> list[str]:
    """Qué cambió entre dos inspecciones (para mostrarlo; la anterior no se toca)."""
    if not prev:
        return []
    out = [f"{k}: {prev.get(k)} → {cur.get(k)}" for k in ("model", "account_ref", "policy_revision") if prev.get(k) != cur.get(k)]
    for cls, v in cur.get("capabilities", {}).items():
        a = prev.get("capabilities", {}).get(cls, {}).get("estado")
        if a != v["estado"]:
            out.append(f"{cls}: {a} → {v['estado']}")
    return out


def current(*, run_id=None, project_root=None, **kw) -> dict:
    """Inspección con la política y el sandbox reales de este proceso."""
    from app.execution import sandbox
    from app.security import permissions
    try:
        pol, err = permissions.current_policy(project_root), None
    except Exception as exc:                                   # noqa: BLE001
        pol, err = None, f"no se pudo resolver la política: {type(exc).__name__}"
    try:
        info = sandbox.detect()
    except Exception:                                          # noqa: BLE001
        info = None
    pend = permissions.APPROVALS.list_pending()
    return snapshot(pol, run_id=run_id, sandbox_requested=sandbox.policy(), sandbox_info=info, pending=pend,
                    policy_error=err, roots=[str(project_root)] if project_root else [], **kw)


def full_trace(run_id: str, *, run_store, span_store) -> dict | None:
    """AND-29: trazado COMPLETO de una ejecución por su id: ciclo de vida y eventos (RunStore) + inspecciones de política +
    pasos medidos (AgentSpanStore, enlazados por `run_ref`) + uso/coste. Todo sanitizado; sin argumentos ni resultados.
    Coste y origen del uso se dicen tal cual: sin dato → «unknown», nunca 0. None si la ejecución no existe."""
    run = run_store.get(run_id)
    if run is None:
        return None
    from app.metrics.agent_spans import summarize_usage
    eventos = [{k: e.get(k) for k in ("seq", "type", "timestamp")} for e in run_store.events(run_id)]
    turno = span_store.by_ref(run_id)
    spans = list(turno["spans"]) if turno else []
    uso = summarize_usage(spans) if turno else {"cost_usd": None, "cost_status": "unknown", "usage_source": None,
                                                 "tokens_in": None, "tokens_out": None}
    tool_events = sum(1 for e in eventos if e["type"] == "tool.started")
    tool_spans = sum(1 for s in spans if s["kind"] == "tool")
    dto = {"schema_version": SCHEMA_VERSION, "run_id": run_id, "run": run, "events": eventos,
           "inspections": run_store.inspections(run_id),
           "agent": ({k: turno[k] for k in ("id", "model", "rounds", "total_ms", "cancelled")} if turno else None),
           "spans": spans, "usage": uso,
           "consistency": {"spans_linked": turno is not None, "tool_events": tool_events, "tool_spans": tool_spans,
                           "tools_match": turno is not None and tool_events == tool_spans}}
    return sanitize(dto)
