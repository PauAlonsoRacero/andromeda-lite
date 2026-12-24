"""summary.py — Resumen de Analíticas para un periodo (1.2).

Junta lo que ya está guardado en disco (trazas del chat, turnos del agente, uso medido por Ollama y herramientas), así que las cifras
no vuelven a cero al reiniciar y todas hablan del mismo periodo. Funciones puras: reciben filas ya leídas.

  · Turno = una respuesta del chat o un turno del agente.
  · Un turno cancelado por la persona cuenta como turno, pero ni como éxito ni como fallo.
  · Aquí un día sin actividad SÍ es un cero (no se usó); una velocidad o un tiempo sin datos es None.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from app.metrics.query import group_rows, percentile, tok_per_s, tool_summary

DAYS = {"7d": 7, "30d": 30}
HOURS = {"1h": 1, "6h": 6, "24h": 24}


def bucket_starts(range_: str, now: float) -> list[float]:
    """Inicio de cada barra en hora local: horas para periodos cortos, días naturales para 7d y 30d (con cambios de hora)."""
    d = datetime.fromtimestamp(now)
    if range_ in DAYS:
        hoy = d.replace(hour=0, minute=0, second=0, microsecond=0)
        return [(hoy - timedelta(days=i)).timestamp() for i in range(DAYS[range_] - 1, -1, -1)]
    hora = now - (d.minute * 60 + d.second + d.microsecond / 1e6)
    return [hora - 3600 * i for i in range(HOURS[range_] - 1, -1, -1)]


def _speed(rows: list[dict]) -> float | None:
    v = tok_per_s(rows)
    return None if v is None else round(v, 1)


def _p(values: list, q: float) -> float | None:
    v = percentile([float(x) for x in values if x and float(x) > 0], q)
    return None if v is None else round(v, 1)


def turns_from(traces: list[dict], runs: list[dict]) -> list[dict]:
    """Filas homogéneas {ts, ms, ok}; ok=None si se canceló."""
    chat = [{"ts": t["ts"], "ms": t.get("latency_ms"), "ok": bool(t.get("success", True))} for t in traces]
    agent = [{"ts": r["ts"], "ms": r.get("total_ms"), "ok": None if r.get("cancelled") else not r.get("failed")} for r in runs]
    return chat + agent


def _within(rows: list[dict], a: float, b: float) -> list[dict]:
    return [r for r in rows if r.get("ts") is not None and a <= r["ts"] <= b]


def _totals(traces: list[dict], runs: list[dict], usage: list[dict]) -> dict:
    turns = turns_from(traces, runs)
    judged = [x for x in turns if x["ok"] is not None]
    fine = [x["ms"] for x in turns if x["ok"]]
    return {
        "turns": len(turns), "chat": len(traces), "agent": len(runs),
        "errors": sum(1 for x in judged if not x["ok"]), "cancelled": len(turns) - len(judged),
        "success_pct": round(100 * sum(1 for x in judged if x["ok"]) / len(judged), 1) if judged else None,
        "p50_ms": _p(fine, .5), "p95_ms": _p(fine, .95), "ttft_p50_ms": _p([t.get("ttft_ms") for t in traces], .5),
        "tokens_in": sum(int(r.get("prompt_eval_count") or 0) for r in usage),
        "tokens_out": sum(int(r.get("eval_count") or 0) for r in usage),
        "tok_per_s": _speed(usage),
    }


def previous_since(range_: str, now: float) -> float:
    """Comienzo del periodo anterior: dura lo mismo que lo que va del actual, para comparar cantidades iguales de tiempo."""
    since = bucket_starts(range_, now)[0]
    return since - (now - since)


def build(range_: str, now: float, *, traces: list[dict], runs: list[dict], usage: list[dict], tools: list[dict],
          capped: bool = False) -> dict:
    """Las filas pueden llegar desde `previous_since`: lo anterior al periodo solo se usa para comparar (`previous`)."""
    starts = bucket_starts(range_, now)
    since = starts[0]
    before = [[r for r in _within(rows, previous_since(range_, now), since) if r["ts"] < since] for rows in (traces, runs, usage)]
    traces, runs, usage, tools = (_within(rows, since, now) for rows in (traces, runs, usage, tools))
    ends = [*starts[1:], float("inf")]
    series = []
    for a, b in zip(starts, ends, strict=True):
        t = _totals(*([r for r in rows if a <= r["ts"] < b] for rows in (traces, runs, usage)))
        series.append({"t": a, **{k: t[k] for k in ("turns", "errors", "success_pct", "p50_ms", "tok_per_s")}})
    models = [{"model": m, "calls": len(rs), "tokens_out": sum(int(r.get("eval_count") or 0) for r in rs),
               "tok_per_s": _speed(rs), "p50": _p([r.get("total_ms") for r in rs], .5)}
              for m, rs in group_rows(usage, "model").items()]
    prev = _totals(*before)
    return {
        "range": range_,
        "since": since,
        "until": now,
        "bucket": "day" if range_ in DAYS else "hour",
        "totals": _totals(traces, runs, usage),
        # Sin actividad antes, o con el historial recortado, no hay con qué comparar.
        "previous": prev if prev["turns"] and not capped else None,
        "series": series,
        "models": sorted(models, key=lambda m: (-m["tokens_out"], m["model"])),
        "tools": tool_summary(tools),
        # Las trazas y los turnos se conservan hasta un máximo: si se alcanzó, el principio del periodo puede faltar.
        "capped": capped,
    }
