"""observability/agent_metrics.py — métricas propias del agente para /metrics (P41).

  andromeda_tool_calls_total{tool} / andromeda_tool_errors_total{tool}  → tool_error_rate por herramienta
  andromeda_tool_selection_accuracy      última medición del banco de tool calling (P12), si existe
  andromeda_goal_completion_rate         ejecuciones terminadas / (terminadas + fallidas) (P57)
  andromeda_router_escalations_total     subidas de nivel de la cascada (P23)
  andromeda_routing_override_total       veces que el usuario forzó otro modelo
  andromeda_memory_false_recall_total    recuerdos inferidos que el usuario corrigió o borró
Contadores en memoria del proceso; nada sale del equipo.
"""
from __future__ import annotations

import threading
from collections import Counter

_L = threading.Lock()
_C: Counter = Counter()
_TOOLS: Counter = Counter()
_ERRS: Counter = Counter()
_ACC: dict = {}


def inc(name: str, n: int = 1) -> None:
    with _L:
        _C[name] += n


def tool(name: str, ok: bool) -> None:
    with _L:
        _TOOLS[name] += 1
        if not ok:
            _ERRS[name] += 1


def set_tool_selection_accuracy(v: float) -> None:
    _ACC["tool_selection_accuracy"] = float(v)


def snapshot() -> dict:
    with _L:
        hechos, fallos = _C["runs_completed"], _C["runs_failed"]
        return {"tool_error_rate": {t: round(_ERRS[t] / n, 4) for t, n in _TOOLS.items() if n},
                "goal_completion_rate": round(hechos / (hechos + fallos), 4) if hechos + fallos else None,
                "router_escalations_total": _C["router_escalations"], "routing_override_total": _C["routing_override"],
                "memory_false_recall_total": _C["memory_false_recall"], **_ACC}


def prometheus_lines() -> list[str]:
    s = snapshot()
    L = [f'andromeda_tool_calls_total{{tool="{t}"}} {n}' for t, n in sorted(_TOOLS.items())]
    L += [f'andromeda_tool_errors_total{{tool="{t}"}} {n}' for t, n in sorted(_ERRS.items())]
    L += [f'andromeda_tool_error_rate{{tool="{t}"}} {r}' for t, r in sorted(s["tool_error_rate"].items())]
    if s["goal_completion_rate"] is not None:
        L.append(f"andromeda_goal_completion_rate {s['goal_completion_rate']}")
    if "tool_selection_accuracy" in s:
        L.append(f"andromeda_tool_selection_accuracy {s['tool_selection_accuracy']}")
    L += [f"andromeda_router_escalations_total {s['router_escalations_total']}", f"andromeda_routing_override_total {s['routing_override_total']}",
          f"andromeda_memory_false_recall_total {s['memory_false_recall_total']}"]
    return L
