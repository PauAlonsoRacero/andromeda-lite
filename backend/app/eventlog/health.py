"""Salud del agente (Fase 17.1/17.4): agrega el registro de eventos que ya existe. Puro, solo metadatos, sin red.

No lee cuerpos (resultados, textos): solo nombre de herramienta, ok, ms, motivo de parada, rondas y contadores."""
from __future__ import annotations

from collections import Counter, defaultdict


def _pct(vals: list[float], p: float) -> float | None:
    if not vals:
        return None
    v = sorted(vals)
    return round(v[min(len(v) - 1, int(p * len(v)))], 1)


def aggregate(events: list[dict]) -> dict:
    tools: dict[str, dict] = defaultdict(lambda: {"calls": 0, "ok": 0, "fail": 0, "cached": 0, "ms": []})
    stops: Counter = Counter()
    rounds: list[float] = []
    ttft: list[float] = []
    runs: set = set()
    plan_done: dict = {}
    breaks: Counter = Counter()
    recalc = 0
    done = cancelled = calls = malformed = compactions = overflow = claims = denied = approvals = 0
    for e in events or []:
        t, p = e.get("type"), e.get("payload") or {}
        if e.get("run_id"):
            runs.add(e["run_id"])
        if t == "tool_call_finished":
            s = tools[str(p.get("name") or "?")]
            s["calls"] += 1
            s["ok" if p.get("ok") else "fail"] += 1
            s["cached"] += 1 if p.get("cached") else 0
            if isinstance(p.get("ms"), (int, float)):
                s["ms"].append(float(p["ms"]))
        elif t == "llm_call":
            if isinstance(p.get("ttft_ms"), (int, float)):
                ttft.append(float(p["ttft_ms"]))
        elif t == "state_change":
            st = p.get("state")
            if st == "stopped":
                stops[str(p.get("reason") or "?")] += 1
            elif st == "done":
                done += 1
                cancelled += 1 if p.get("cancelled") else 0
                calls += int(p.get("calls") or 0)
                malformed += int(p.get("malformed") or 0)
                if isinstance(p.get("rounds"), (int, float)):
                    rounds.append(float(p["rounds"]))
            elif st == "context_overflow":
                overflow += 1
        elif t == "todo_update":                       # línea base de 15.4: cuántos pasos `done` llevan evidencia
            for st in p.get("steps") or []:
                if st.get("status") == "done":
                    k = (e.get("run_id"), st.get("text"))
                    plan_done[k] = plan_done.get(k, False) or bool(st.get("evidence"))
        elif t == "compaction":
            compactions += 1
            if p.get("prefix_break_at") is not None:                  # 15.5: motivo y coste de cada rotura de prefijo
                breaks[str(p.get("reason") or "?")] += 1
                recalc += int(p.get("recomputed_tokens") or 0)
        elif t == "claim_unverified":
            claims += 1
        elif t == "policy_denied":
            denied += 1
        elif t == "approval":
            approvals += 1
    por_tool = []
    for name, s in sorted(tools.items(), key=lambda kv: -kv[1]["calls"]):
        por_tool.append({"name": name, "calls": s["calls"], "ok": s["ok"], "fail": s["fail"], "cached": s["cached"],
                         "success_rate": round(s["ok"] / s["calls"], 3) if s["calls"] else None,
                         "ms_p50": _pct(s["ms"], 0.5), "ms_p95": _pct(s["ms"], 0.95)})
    return {
        "runs": len(runs), "finished": done, "cancelled": cancelled,
        "tools": por_tool, "stops": dict(stops.most_common()),
        "rounds_p50": _pct(rounds, 0.5), "rounds_p95": _pct(rounds, 0.95),
        "ttft_p50_ms": _pct(ttft, 0.5), "ttft_p95_ms": _pct(ttft, 0.95), "ttft_samples": len(ttft),
        "compactions": compactions, "compactions_per_run": round(compactions / len(runs), 2) if runs else None,
        "context_overflow": overflow, "claims_unverified": claims, "policy_denied": denied, "approvals": approvals,
        "plan_done_steps": len(plan_done), "plan_done_without_evidence": sum(1 for v in plan_done.values() if not v),
        "prefix_breaks": dict(breaks), "prefix_break_recomputed_tokens": recalc,
        "tool_calls": calls, "malformed_calls": malformed,
        "malformed_rate": round(malformed / calls, 3) if calls else None,
    }
