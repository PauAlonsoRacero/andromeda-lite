"""stats.py — núcleo estadístico de Andromeda Dev ([P] 2, [A] 18). Solo biblioteca estándar.

Reglas que implementa:
  · Percentiles con tamaño de muestra: p99 solo con N >= 100 (si no, None y el máximo aparte).
  · Intervalo por bootstrap sobre la mediana, determinista (semilla fija).
  · Histogramas de escala logarítmica, de tamaño acotado y fusionables sin perder la cola.
  · Wilson sobre decididos; McNemar exacto (sin chi-cuadrado con pocas discordantes).
  · Regresión lineal con intervalo (pendientes de fuga) y pendiente log-log (escalado).
  · Tiempo exclusivo de spans y cobertura de atribución.
Un dato ausente es None, nunca 0.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Iterable, Sequence

# ── Percentiles y resumen ────────────────────────────────────────────────────────────────────────────────────────


def percentile(sorted_xs: Sequence[float], q: float) -> float | None:
    """Percentil q (0..100) por interpolación lineal (tipo 7). None si no hay datos."""
    n = len(sorted_xs)
    if n == 0:
        return None
    if n == 1:
        return float(sorted_xs[0])
    pos = (q / 100.0) * (n - 1)
    lo = int(math.floor(pos))
    hi = min(lo + 1, n - 1)
    frac = pos - lo
    return float(sorted_xs[lo] + (sorted_xs[hi] - sorted_xs[lo]) * frac)


def bootstrap_ci(xs: Sequence[float], stat=None, b: int = 2000, alpha: float = 0.05, seed: int = 1234) -> tuple[float, float] | None:
    """Intervalo bootstrap percentil de `stat` (mediana por defecto). None con menos de 2 datos."""
    n = len(xs)
    if n < 2:
        return None
    stat = stat or (lambda v: percentile(sorted(v), 50))
    rng = random.Random(seed)
    vals = []
    for _ in range(b):
        sample = [xs[rng.randrange(n)] for _ in range(n)]
        vals.append(stat(sample))
    vals.sort()
    return (percentile(vals, 100 * alpha / 2), percentile(vals, 100 * (1 - alpha / 2)))


def summarize(xs: Iterable[float], ci: bool = True) -> dict:
    """Resumen de una muestra: N, dispersión y percentiles. p95 solo con N >= 20, p99 solo con N >= 100, IC bootstrap solo con N >= 5."""
    data = sorted(float(x) for x in xs if x is not None and not math.isnan(x))
    n = len(data)
    if n == 0:
        return {"n": 0, "min": None, "max": None, "mean": None, "cv": None, "p50": None, "p90": None, "p95": None, "p99": None, "p50_ci": None}
    mean = sum(data) / n
    var = sum((x - mean) ** 2 for x in data) / (n - 1) if n > 1 else 0.0
    sd = math.sqrt(var)
    return {
        "n": n, "min": data[0], "max": data[-1], "mean": mean,
        "cv": (sd / mean) if mean else None,
        "p50": percentile(data, 50), "p90": percentile(data, 90), "p95": percentile(data, 95) if n >= 20 else None,
        "p99": percentile(data, 99) if n >= 100 else None,
        "p50_ci": bootstrap_ci(data) if ci and n >= 5 else None,
    }


# ── Histograma logarítmico fusionable ────────────────────────────────────────────────────────────────────────────


@dataclass
class LogHistogram:
    """Cubos de ancho relativo constante (error relativo ≲ (gamma-1)/2). Tamaño acotado por el rango de valores."""
    gamma: float = 1.02
    buckets: dict[int, int] = field(default_factory=dict)
    zeros: int = 0
    n: int = 0
    lo: float | None = None
    hi: float | None = None

    def _idx(self, v: float) -> int:
        return math.ceil(math.log(v) / math.log(self.gamma))

    def _val(self, i: int) -> float:  # punto medio geométrico del cubo
        return 2 * (self.gamma ** i) / (1 + self.gamma)

    def add(self, v: float, count: int = 1) -> None:
        if v is None or math.isnan(v) or v < 0:
            return
        self.n += count
        self.lo = v if self.lo is None else min(self.lo, v)
        self.hi = v if self.hi is None else max(self.hi, v)
        if v == 0:
            self.zeros += count
            return
        i = self._idx(v)
        self.buckets[i] = self.buckets.get(i, 0) + count

    def extend(self, xs: Iterable[float]) -> "LogHistogram":
        for x in xs:
            self.add(x)
        return self

    def merge(self, other: "LogHistogram") -> "LogHistogram":
        if abs(other.gamma - self.gamma) > 1e-12:
            raise ValueError("histogramas con distinta precisión no se pueden fusionar")
        out = LogHistogram(self.gamma)
        for h in (self, other):
            for i, c in h.buckets.items():
                out.buckets[i] = out.buckets.get(i, 0) + c
            out.zeros += h.zeros
            out.n += h.n
            for v in (h.lo, h.hi):
                if v is not None:
                    out.lo = v if out.lo is None else min(out.lo, v)
                    out.hi = v if out.hi is None else max(out.hi, v)
        return out

    def quantile(self, q: float) -> float | None:
        """q en 0..100. Los extremos devuelven el mínimo y el máximo exactos (la cola no se pierde)."""
        if self.n == 0:
            return None
        if q <= 0:
            return self.lo
        if q >= 100:
            return self.hi
        rank = (q / 100.0) * (self.n - 1)
        seen = self.zeros
        if rank < seen:
            return 0.0
        for i in sorted(self.buckets):
            seen += self.buckets[i]
            if rank < seen:
                return min(max(self._val(i), self.lo), self.hi)
        return self.hi

    def ecdf(self, points: int = 60) -> list[tuple[float, float]]:
        """Pares (valor, fracción acumulada) para dibujar, reducidos a `points` cubos como máximo."""
        if self.n == 0:
            return []
        cells = []
        acc = self.zeros
        if self.zeros:
            cells.append((0.0, acc / self.n))
        for i in sorted(self.buckets):
            acc += self.buckets[i]
            cells.append((min(max(self._val(i), self.lo), self.hi), acc / self.n))
        if len(cells) > points:
            step = len(cells) / points
            cells = [cells[min(len(cells) - 1, int(k * step))] for k in range(points)] + [cells[-1]]
        return cells

    def to_dict(self) -> dict:
        return {"gamma": self.gamma, "n": self.n, "lo": self.lo, "hi": self.hi, "zeros": self.zeros,
                "buckets": {str(k): v for k, v in sorted(self.buckets.items())}}

    @classmethod
    def from_dict(cls, d: dict) -> "LogHistogram":
        h = cls(gamma=d["gamma"], zeros=d.get("zeros", 0), n=d["n"], lo=d.get("lo"), hi=d.get("hi"))
        h.buckets = {int(k): v for k, v in d["buckets"].items()}
        return h


# ── Proporciones y comparación emparejada ────────────────────────────────────────────────────────────────────────


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float, float] | None:
    """(proporción, inferior, superior). None si n == 0: sin decididos no hay tasa (no es 0 %)."""
    if n <= 0:
        return None
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (p, max(0.0, centre - half), min(1.0, centre + half))


def mcnemar_exact(b: int, c: int) -> dict:
    """McNemar exacto bilateral sobre las parejas discordantes: b (A pasa, B falla) y c (A falla, B pasa).
    No usa chi-cuadrado: con pocas discordantes no es válido. Con b + c == 0 no hay base para declarar nada."""
    n = b + c
    if n == 0:
        return {"b": b, "c": c, "n_discordantes": 0, "p": None, "significativo": False, "motivo": "sin parejas discordantes"}
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(0, k + 1)) / (2 ** n)
    p = min(1.0, 2 * tail)
    ok = n >= 6 and p < 0.05
    motivo = "base insuficiente (menos de 6 discordantes)" if n < 6 else ("p < 0,05" if ok else "p ≥ 0,05")
    return {"b": b, "c": c, "n_discordantes": n, "p": p, "significativo": ok, "motivo": motivo}


def sign_test(diffs: Sequence[float]) -> dict:
    pos = sum(1 for d in diffs if d > 0)
    neg = sum(1 for d in diffs if d < 0)
    r = mcnemar_exact(pos, neg)
    return {"mas": pos, "menos": neg, "empates": len(diffs) - pos - neg, "p": r["p"]}


def compare_medians(a: Sequence[float], b: Sequence[float], boots: int = 2000, seed: int = 7) -> dict:
    """Diferencia de medianas (b − a) con intervalo bootstrap independiente. Con N < 5 por lado: evidencia insuficiente."""
    if len(a) < 2 or len(b) < 2:
        return {"delta": None, "ci": None, "veredicto": "sin datos suficientes", "na": len(a), "nb": len(b)}
    rng = random.Random(seed)
    med = lambda v: percentile(sorted(v), 50)
    base = med(b) - med(a)
    ds = []
    for _ in range(boots):
        sa = [a[rng.randrange(len(a))] for _ in range(len(a))]
        sb = [b[rng.randrange(len(b))] for _ in range(len(b))]
        ds.append(med(sb) - med(sa))
    ds.sort()
    ci = (percentile(ds, 2.5), percentile(ds, 97.5))
    if min(len(a), len(b)) < 5:
        v = "evidencia insuficiente (N < 5)"
    elif ci[0] > 0:
        v = "empeora"
    elif ci[1] < 0:
        v = "mejora"
    else:
        v = "sin diferencia distinguible"
    return {"delta": base, "ci": ci, "veredicto": v, "na": len(a), "nb": len(b)}


# ── Regresión ────────────────────────────────────────────────────────────────────────────────────────────────────

_T95 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228, 11: 2.201, 12: 2.179,
        13: 2.160, 14: 2.145, 15: 2.131, 16: 2.120, 17: 2.110, 18: 2.101, 19: 2.093, 20: 2.086, 21: 2.080, 22: 2.074, 23: 2.069,
        24: 2.064, 25: 2.060, 26: 2.056, 27: 2.052, 28: 2.048, 29: 2.045, 30: 2.042}


def linreg(xs: Sequence[float], ys: Sequence[float]) -> dict | None:
    """Mínimos cuadrados con error estándar e intervalo del 95 % de la pendiente. None con menos de 3 puntos."""
    n = len(xs)
    if n < 3 or n != len(ys):
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return None
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=False))
    slope = sxy / sxx
    icpt = my - slope * mx
    resid = [y - (icpt + slope * x) for x, y in zip(xs, ys, strict=False)]
    s2 = sum(r * r for r in resid) / (n - 2)
    se = math.sqrt(s2 / sxx)
    t = _T95.get(n - 2, 1.96)
    return {"slope": slope, "intercept": icpt, "se": se, "ci": (slope - t * se, slope + t * se), "n": n}


def loglog_slope(sizes: Sequence[float], times: Sequence[float]) -> dict | None:
    """Pendiente en escala log-log: ≈1 lineal, ≈2 cuadrático. Ignora valores no positivos."""
    pts = [(math.log(s), math.log(t)) for s, t in zip(sizes, times, strict=False) if s and t and s > 0 and t > 0]
    if len(pts) < 3:
        return None
    return linreg([p[0] for p in pts], [p[1] for p in pts])


# ── Spans: tiempo exclusivo y cobertura de atribución ────────────────────────────────────────────────────────────


def exclusive_times(spans: Sequence[dict]) -> dict[str, float]:
    """Cada span: {id, parent, start, end, category}. Tiempo exclusivo = duración − duración de los hijos directos."""
    dur = {s["id"]: max(0.0, s["end"] - s["start"]) for s in spans}
    child_sum: dict[str, float] = {}
    for s in spans:
        if s.get("parent") in dur:
            child_sum[s["parent"]] = child_sum.get(s["parent"], 0.0) + dur[s["id"]]
    return {sid: max(0.0, d - child_sum.get(sid, 0.0)) for sid, d in dur.items()}


def attribution(total: float, spans: Sequence[dict]) -> dict:
    """Reparte `total` entre categorías por tiempo exclusivo; lo que no cubre ningún span es `unattributed`.
    La cobertura es la parte asignada a una categoría distinta de `unattributed`."""
    excl = exclusive_times(spans)
    by_cat: dict[str, float] = {}
    for s in spans:
        by_cat[s["category"]] = by_cat.get(s["category"], 0.0) + excl[s["id"]]
    assigned = sum(v for k, v in by_cat.items() if k != "unattributed")
    rest = max(0.0, total - sum(by_cat.values()))
    by_cat["unattributed"] = by_cat.get("unattributed", 0.0) + rest
    cov = (assigned / total) if total > 0 else None
    return {"total": total, "by_category": by_cat, "coverage": cov}
