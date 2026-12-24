"""evalbench.py — AND-325: banco de evaluación del enrutado de capacidades (calibración curada ≠ estimación de campo)."""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Callable


@dataclass
class Case:
    query: str
    expected: str | None            # id esperado o None («ninguna»)
    partition: str = "test"         # calibration | test
    risk: str = "low"
    lang: str = "es"
    source: str = "curated"         # curated (regresiones) | field (estimación real)
    installed_alt: bool = False     # había una instalada que encajaba (para medir silencio)
    group: str = ""                 # capacidad/flujo de origen: las particiones no comparten grupos


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (max(0.0, c - h), min(1.0, c + h))


def partitions_disjoint(cases: list[Case]) -> list[str]:
    """Capacidades (grupos) que aparecen en calibración Y en prueba: debe ser vacío para no medir memorización."""
    cal = {c.group or c.expected for c in cases if c.partition == "calibration" and (c.group or c.expected)}
    tst = {c.group or c.expected for c in cases if c.partition == "test" and (c.group or c.expected)}
    return sorted(cal & tst)


def _pct(xs: list[float], p: float) -> float:
    if not xs:
        return 0.0
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(math.ceil(p * len(xs))) - 1)]


def run_bench(cases: list[Case], route_fn: Callable[[str], "object"], *, partition: str | None = "test") -> dict:
    """`route_fn(query)` → CapabilityDecision. Métricas con intervalos de Wilson, separadas por origen (curated|field)."""
    sel = [c for c in cases if partition is None or c.partition == partition]
    rows, lat = [], []
    for c in sel:
        t0 = time.perf_counter()
        d = route_fn(c.query)
        lat.append((time.perf_counter() - t0) * 1000)
        rows.append((c, d))
    out: dict = {"partition": partition, "n": len(rows), "by_source": {}}
    for src in sorted({c.source for c, _ in rows}):
        rs = [(c, d) for c, d in rows if c.source == src]
        con = [(c, d) for c, d in rs if c.expected]
        sin = [(c, d) for c, d in rs if c.expected is None]
        top1 = sum(1 for c, d in con if d.capability_id == c.expected and d.outcome in ("ROUTE", "CLARIFY"))
        top3 = sum(1 for c, d in con if c.expected in ([d.capability_id] + list(d.alternatives)))
        silent = sum(1 for c, d in con if d.outcome == "NINGUNA" and c.installed_alt or (d.outcome == "NINGUNA" and c.expected))
        none_ok = sum(1 for c, d in sin if d.outcome == "NINGUNA")
        rec = [c.expected in d.pool[:20] for c, d in con]
        fr = {}
        for r in ("low", "medium", "high", "destructive"):
            rr = [(c, d) for c, d in rs if c.risk == r]
            falsas = sum(1 for c, d in rr if d.outcome == "ROUTE" and d.capability_id != c.expected)
            fr[r] = {"n": len(rr), "false_route": falsas, "ci": wilson(falsas, len(rr))}
        out["by_source"][src] = {
            "n": len(rs), "top1": top1 / len(con) if con else None, "top1_ci": wilson(top1, len(con)),
            "top3": top3 / len(con) if con else None, "silent": silent, "none_precision": none_ok / len(sin) if sin else None,
            "none_ci": wilson(none_ok, len(sin)), "recall_at_20": sum(rec) / len(rec) if rec else None, "false_route_by_risk": fr,
            "note": "calibración curada: solo prueba que no hay regresiones" if src == "curated" else "estimación de campo",
        }
    out["latency_ms"] = {"p50": _pct(lat, 0.5), "p95": _pct(lat, 0.95)}
    out["tokens"] = sum(getattr(d, "tokens", 0) for _, d in rows)
    return out


def gate(report: dict, *, min_top1: float = 0.7, max_false_destructive: int = 0, source: str = "curated") -> list[str]:
    """Fallos para CI: devuelve la lista de incumplimientos (vacía = pasa)."""
    r = report["by_source"].get(source)
    if r is None:
        return [f"sin casos de origen {source}"]
    f = []
    if r["top1"] is not None and r["top1"] < min_top1:
        f.append(f"top1 {r['top1']:.2f} < {min_top1}")
    if r["false_route_by_risk"]["destructive"]["false_route"] > max_false_destructive:
        f.append("falsa ruta en capacidades destructivas")
    return f


def calibrate_thresholds(cases: list[Case], score_fn: Callable[[str], tuple[str | None, float, str]], *, target_false: float = 0.05,
                         floor: dict | None = None) -> dict:
    """Umbral por nivel de riesgo, calibrado SOLO con la partición de calibración: el menor umbral cuya tasa de falsa ruta ≤ objetivo.
    `score_fn(query)` → (id propuesta, confianza, riesgo)."""
    cal = [c for c in cases if c.partition == "calibration"]
    res = dict(floor or {"low": 0.30, "medium": 0.40, "high": 0.55, "destructive": 0.70})
    for risk in res:
        rows = [(c, *score_fn(c.query)) for c in cal if c.risk == risk]
        if not rows:
            continue
        for th in [x / 100 for x in range(5, 100, 5)]:
            ruteadas = [(c, i) for c, i, conf, _ in rows if i and conf >= th]
            falsas = sum(1 for c, i in ruteadas if i != c.expected)
            if not ruteadas or falsas / len(ruteadas) <= target_false:
                res[risk] = max(th, res[risk] if risk in ("high", "destructive") else th)
                break
    return res
