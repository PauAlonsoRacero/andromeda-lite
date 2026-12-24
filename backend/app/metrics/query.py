"""
query.py — Consulta unificada de métricas para los gráficos de MLOps (1.3).

Un único contrato para todos los widgets:
    query_metric(metric, rows, range_s, bucket_s, now) -> {"series": [{"t", "v"}], "unit", "meta"}
Las funciones son puras (reciben filas ya leídas), así se prueban sin disco.

Reglas:
  · Un bucket sin datos NO se rellena con ceros: se omite (un hueco no es un cero).
  · Percentiles con interpolación lineal; con menos de MIN_N muestras en el
    conjunto total, meta.low_sample = true para que la UI no finja precisión.
  · Nada de estas métricas sale de Ollama más allá de lo que Ollama informa:
    no hay cola ni KV-cache (no se prometen).
"""
from __future__ import annotations

import math
from collections.abc import Callable
from datetime import datetime, timezone

RANGES = {"1h": 3600, "6h": 6 * 3600, "24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400}
BUCKETS = (60, 300, 900, 3600, 4 * 3600, 86400)
MIN_N = 20          # por debajo, los percentiles son orientativos
MAX_POINTS = 120


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    if len(s) == 1:
        return s[0]
    k = (len(s) - 1) * q
    lo, hi = math.floor(k), math.ceil(k)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def pick_bucket(range_s: int) -> int:
    for b in BUCKETS:
        if range_s / b <= MAX_POINTS:
            return b
    return BUCKETS[-1]


def parse_ts(value) -> float | None:
    """Epoch (s) a partir de número o ISO-8601 (con o sin 'Z'/zona; sin zona = UTC)."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.timestamp()


# ── Definición de métricas ─────────────────────────────────────────────────
# fuente "usage" (medido por Ollama) o "traces" (trazas de Andromeda)
# agg: recibe la lista de filas de un bucket → valor | None
def _vals(key: str) -> Callable[[list[dict]], list[float]]:
    return lambda rows: [float(r[key]) for r in rows if r.get(key) is not None and float(r[key]) > 0]


def _pct(key: str, q: float):
    f = _vals(key)
    return lambda rows: percentile(f(rows), q)


def _sum(key: str):
    return lambda rows: float(sum(float(r.get(key) or 0) for r in rows))


def _rate(pred):
    return lambda rows: (100.0 * sum(1 for r in rows if pred(r)) / len(rows)) if rows else None


def tok_per_s(rows: list[dict]) -> float | None:
    """Tokens generados entre tiempo generando (no la media de medias, que infla las respuestas cortas)."""
    ok = [r for r in rows if r.get("eval_ms") and r.get("eval_count")]
    ms = sum(float(r["eval_ms"]) for r in ok)
    return sum(int(r["eval_count"]) for r in ok) / (ms / 1000.0) if ms > 0 else None


def _ctx_fill(rows):
    out = [100.0 * r["prompt_eval_count"] / r["num_ctx"] for r in rows if r.get("num_ctx") and r.get("prompt_eval_count")]
    return sum(out) / len(out) if out else None


def _mean(rows, key):
    v = [float(r[key]) for r in rows if r.get(key) is not None]
    return sum(v) / len(v) if v else None


def _max(rows, key):
    v = [float(r[key]) for r in rows if r.get(key) is not None]
    return max(v) if v else None


METRICS: dict[str, dict] = {
    "tokens_in":    {"source": "usage",  "unit": "tokens", "agg": _sum("prompt_eval_count"),
                     "title": "Tokens de entrada", "question": "¿Cuánto contexto envío?"},
    "tokens_out":   {"source": "usage",  "unit": "tokens", "agg": _sum("eval_count"),
                     "title": "Tokens de salida", "question": "¿Cuánto genera el modelo?"},
    "tok_per_s":    {"source": "usage",  "unit": "tok/s", "agg": tok_per_s,
                     "title": "Velocidad de generación", "question": "¿Va rápido el modelo?"},
    "latency_p50":  {"source": "usage",  "unit": "ms", "agg": _pct("total_ms", .5),
                     "title": "Latencia p50", "question": "¿Cuánto tarda una respuesta típica?"},
    "latency_p95":  {"source": "usage",  "unit": "ms", "agg": _pct("total_ms", .95),
                     "title": "Latencia p95", "question": "¿Cómo son las respuestas lentas?"},
    "latency_p99":  {"source": "usage",  "unit": "ms", "agg": _pct("total_ms", .99),
                     "title": "Latencia p99", "question": "¿Y las peores?"},
    "context_fill": {"source": "usage",  "unit": "%", "agg": _ctx_fill,
                     "title": "Contexto usado", "question": "¿Me acerco al límite de la ventana?"},
    "truncations":  {"source": "usage",  "unit": "n", "agg": _sum("truncated"),
                     "title": "Posibles truncados", "question": "¿Se está recortando mi prompt?"},
    "model_loads":  {"source": "usage",  "unit": "n", "agg": lambda rows: float(sum(1 for r in rows if (r.get("load_ms") or 0) > 1000)),
                     "title": "Cargas del modelo", "question": "¿Se recarga el modelo sin necesidad?"},
    "requests":     {"source": "traces", "unit": "n", "agg": lambda rows: float(len(rows)),
                     "title": "Peticiones", "question": "¿Cuánto se usa?"},
    "ttft_p50":     {"source": "traces", "unit": "ms", "agg": _pct("ttft_ms", .5),
                     "title": "Primer token p50", "question": "¿Cuánto tarda en empezar a responder?"},
    "ttft_p95":     {"source": "traces", "unit": "ms", "agg": _pct("ttft_ms", .95),
                     "title": "Primer token p95", "question": "¿Y en los casos lentos?"},
    "error_rate":   {"source": "traces", "unit": "%", "agg": _rate(lambda r: not r.get("success", True)),
                     "title": "Tasa de error", "question": "¿Falla algo?"},
    "degraded_rate": {"source": "traces", "unit": "%", "agg": _rate(lambda r: bool(r.get("degraded"))),
                      "title": "Respuestas degradadas", "question": "¿Cuántas veces cayó a un plan B?"},
    # Herramientas del agente (fase 2): filas {ts, tool, ms, ok, denied}. Una acción denegada NO es un fallo de la herramienta.
    "tool_calls":   {"source": "tools", "unit": "n", "agg": lambda rows: float(sum(1 for r in rows if not r.get("denied"))),
                     "title": "Llamadas a herramientas", "question": "¿Qué tanto trabaja el agente?"},
    "tool_error_rate": {"source": "tools", "unit": "%",
                        "agg": lambda rows: _rate(lambda r: not r.get("ok", True))([r for r in rows if not r.get("denied")]),
                        "title": "Tasa de error de herramientas", "question": "¿Falla alguna herramienta?"},
    "tool_latency_p95": {"source": "tools", "unit": "ms", "agg": _pct("ms", .95),
                         "title": "Latencia p95 de herramientas", "question": "¿Cuál tarda más?"},
    # GPU NVIDIA (fase 3): filas {ts, vram_pct, temp_c, power_w, util_pct, sample_ms}; los None no se cuentan como 0
    "vram_used_pct": {"source": "gpu", "unit": "%", "agg": lambda rows: _mean(rows, "vram_pct"),
                      "title": "VRAM usada", "question": "¿Me acerco a quedarme sin VRAM?"},
    "gpu_temp_c":    {"source": "gpu", "unit": "°C", "agg": lambda rows: _max(rows, "temp_c"),
                      "title": "Temperatura de la GPU", "question": "¿Se calienta demasiado?"},
    "gpu_power_w":   {"source": "gpu", "unit": "W", "agg": lambda rows: _mean(rows, "power_w"),
                      "title": "Potencia de la GPU", "question": "¿Cuánto consume?"},
    "gpu_util_pct":  {"source": "gpu", "unit": "%", "agg": lambda rows: _mean(rows, "util_pct"),
                      "title": "Uso de la GPU", "question": "¿La estoy aprovechando?"},
    "gpu_sample_ms": {"source": "gpu", "unit": "ms", "agg": lambda rows: _mean(rows, "sample_ms"),
                      "title": "Coste de muestrear la GPU", "question": "¿Cuánto cuesta mirar la GPU?"},
}


def tool_summary(rows: list[dict]) -> list[dict]:
    """Por herramienta: llamadas, errores, tasa de error y latencias. Las denegadas se cuentan aparte."""
    out = []
    for name, rs in group_rows(rows, "tool").items():
        done = [r for r in rs if not r.get("denied")]
        ms = [float(r["ms"]) for r in done if r.get("ms") is not None]
        errs = sum(1 for r in done if not r.get("ok", True))
        out.append({"tool": name, "calls": len(done), "errors": errs, "denied": len(rs) - len(done),
                    "error_rate": round(100.0 * errs / len(done), 2) if done else None,
                    "p50": None if not ms else round(percentile(ms, .5), 1), "p95": None if not ms else round(percentile(ms, .95), 1),
                    "low_sample": len(done) < 5})
    return sorted(out, key=lambda x: -x["calls"])


def catalog() -> list[dict]:
    return [{"id": k, "title": v["title"], "question": v["question"], "unit": v["unit"], "source": v["source"],
             "minEdition": "lite"} for k, v in METRICS.items()]


def query_metric(metric: str, rows: list[dict], range_s: int, bucket_s: int | None = None,
                 now: float | None = None) -> dict:
    spec = METRICS[metric]
    import time as _t
    now = _t.time() if now is None else now
    bucket_s = bucket_s or pick_bucket(range_s)
    start = now - range_s
    inside = [r for r in rows if (r.get("ts") is not None and start <= r["ts"] <= now)]
    buckets: dict[int, list[dict]] = {}
    for r in inside:
        buckets.setdefault(int(r["ts"] // bucket_s) * bucket_s, []).append(r)
    series = []
    for t in sorted(buckets):
        v = spec["agg"](buckets[t])
        if v is not None:
            series.append({"t": t, "v": round(v, 3)})
    allv = spec["agg"](inside) if inside else None
    return {
        "series": series,
        "unit": spec["unit"],
        "meta": {"metric": metric, "bucket_s": bucket_s, "range_s": range_s, "n": len(inside),
                 "total": None if allv is None else round(allv, 3),
                 "low_sample": len(inside) < MIN_N, "source": spec["source"]},
    }


def group_rows(rows: list[dict], key: str) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for r in rows:
        out.setdefault(str(r.get(key) or "—"), []).append(r)
    return out
