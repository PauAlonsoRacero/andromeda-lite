"""
quality.py — Calidad percibida con incertidumbre honesta (1.3, fase 4).

La única señal de calidad que Andromeda tiene del usuario son sus 👍/👎. Con pocos votos un porcentaje engaña
(2 de 2 = «100 %»), así que aquí se calcula el intervalo de confianza de Wilson al 95 % y, bajo MIN_LABELS votos,
la interfaz debe decir «no hay votos suficientes» en vez de mostrar una nota falsamente precisa.
  · Se cuenta un voto por respuesta (el último de cada request_id).
  · Si el voto no trae request_id, cuenta como voto suelto.
  · Solo hay los votos recientes que guarda FeedbackStore (hay un tope): no es un histórico completo.
No hay «juez automático» en Lite: esto mide lo que el usuario valoró, no la calidad objetiva.
"""
from __future__ import annotations

import math

from app.metrics.query import parse_ts

MIN_LABELS = 30
Z95 = 1.959963984540054


def wilson(up: int, n: int, z: float = Z95) -> tuple[float, float] | None:
    """Intervalo de Wilson para una proporción; None si n = 0. Devuelve fracciones 0..1."""
    if n <= 0:
        return None
    p = up / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (c - h) / d), min(1.0, (c + h) / d)


def dedupe(recent: list[dict]) -> list[dict]:
    """`recent` viene con lo más nuevo primero: se queda el voto más reciente de cada request_id."""
    seen, out = set(), []
    for r in recent:
        rid = r.get("request_id")
        if rid:
            if rid in seen:
                continue
            seen.add(rid)
        out.append(r)
    return out


def _summary(rows: list[dict]) -> dict:
    n = len(rows)
    up = sum(1 for r in rows if r.get("positive"))
    ci = wilson(up, n)
    return {"n": n, "up": up, "down": n - up,
            "rate": None if not n else round(100.0 * up / n, 1),
            "ci": None if ci is None else [round(100 * ci[0], 1), round(100 * ci[1], 1)],
            "enough": n >= MIN_LABELS}


def report(recent: list[dict], since: float | None = None) -> dict:
    rows = []
    for r in dedupe(recent):
        ts = parse_ts(r.get("at"))
        if since is not None and (ts is None or ts < since):
            continue
        rows.append({**r, "ts": ts})
    by_model = {}
    for r in rows:
        by_model.setdefault(r.get("model") or "—", []).append(r)
    daily = {}
    for r in rows:
        if r["ts"] is not None:
            daily.setdefault(int(r["ts"] // 86400) * 86400, []).append(r)
    return {"overall": _summary(rows), "min_labels": MIN_LABELS,
            "models": sorted(({"model": m, **_summary(v)} for m, v in by_model.items()), key=lambda x: -x["n"]),
            "daily": [{"t": t, **_summary(v)} for t, v in sorted(daily.items())]}
