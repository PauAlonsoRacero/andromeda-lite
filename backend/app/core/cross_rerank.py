"""core/cross_rerank.py — etapa de reordenación con cross-encoder LOCAL (Maestro 12 · AND-215).

Flujo: ~20 candidatos de la búsqueda híbrida → cross-encoder → se conservan 5. Garantías:
  · Degradación elegante: sin modelo/paquete, o si el reranker falla, devuelve el orden fusionado CON AVISO (nunca rompe).
  · Puntuación CRUDA del reranker (logit) para umbrales: es comparable entre consultas; la normalizada por consulta no.
  · Presupuesto de latencia con la primera llamada (carga + calentamiento) y las siguientes por separado; tras
    `max_strikes` llamadas seguidas fuera de presupuesto la etapa se desactiva con aviso.
  · Solo se activa si mejora MRR@k / Recall@k en el banco propio (AND-220): `decide_enable`.
  · Sin API remota: `load_local_reranker` solo usa sentence-transformers si YA está instalado y el modelo YA está en la caché
    local (local_files_only); si no, devuelve (None, motivo). No instala ni descarga nada.
Modelos candidatos por idioma (configurables por entorno; no medidos aquí): inglés pequeño y multilingüe.
"""
from __future__ import annotations

import importlib.util
import math
import numbers
import os
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

CANDIDATES = 20
KEEP = 5
BUDGET_FIRST_MS = 20_000.0      # primera llamada: incluye carga/calentamiento del modelo
BUDGET_NEXT_MS = 2_500.0        # siguientes
MAX_STRIKES = 3
NEXT_WINDOW = 256               # ventana acotada de latencias «siguientes» (AME-023): memoria constante
HIST_EDGES_MS = (50.0, 100.0, 250.0, 500.0, 1000.0, 2500.0, 5000.0)   # histograma acumulado (sin tope de llamadas)

# Catálogo de candidatos (sobrescribibles con ANDROMEDA_RERANK_MODEL_EN / ANDROMEDA_RERANK_MODEL_MULTI).
_DEFAULTS = {"en": "cross-encoder/ms-marco-MiniLM-L-6-v2", "multi": "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"}


def model_key_for(lang: str) -> str:
    return "en" if (lang or "").lower().split("-")[0] == "en" else "multi"


def model_for(lang: str) -> str:
    k = model_key_for(lang)
    return os.environ.get(f"ANDROMEDA_RERANK_MODEL_{k.upper()}") or _DEFAULTS[k]


class CrossReranker:
    """Envuelve un `predict([(consulta, texto), ...]) -> [puntuación cruda]` (inyectable: en tests, uno falso)."""

    def __init__(self, predict: Callable[[list[tuple[str, str]]], Sequence[float]], name: str = "custom", lang: str = "multi",
                 budget_first_ms: float = BUDGET_FIRST_MS, budget_next_ms: float = BUDGET_NEXT_MS,
                 max_strikes: int = MAX_STRIKES, clock: Callable[[], float] = time.perf_counter,
                 window: int = NEXT_WINDOW, load_ms: float | None = None):
        self.predict, self.name, self.lang = predict, name, lang
        self.budget_first_ms, self.budget_next_ms, self.max_strikes = budget_first_ms, budget_next_ms, max_strikes
        self._clock = clock
        self.calls = 0
        self.first_ms: float | None = None
        self.next_ms: deque[float] = deque(maxlen=max(1, window))   # SOLO las últimas `window` (antes crecía sin tope)
        self.next_count = 0
        self.next_total_ms = 0.0
        self.next_max_ms = 0.0
        self.hist = [0] * (len(HIST_EDGES_MS) + 1)                  # cubos acumulados de TODAS las llamadas «siguientes»
        self.load_ms = load_ms                                      # carga del modelo (la rellena `load_local_reranker`)
        self.warmup_ms: float | None = None                         # calentamiento explícito (`warmup`)
        self.warmed = False
        self.strikes = 0
        self.disabled_reason = ""

    @property
    def disabled(self) -> bool:
        return bool(self.disabled_reason)

    def score(self, query: str, texts: list[str]) -> list[float]:
        """Puntuaciones crudas, una por texto. Lanza si falla o devuelve algo inválido (el llamador degrada)."""
        if self.disabled:
            raise RuntimeError(self.disabled_reason)
        t0 = self._clock()
        raw = list(self.predict([(query, t) for t in texts]))
        ms = (self._clock() - t0) * 1000
        # numpy.float32/float64 son numbers.Real pero no `float`: se convierten ANTES de validar la finitud
        if len(raw) != len(texts) or not all(isinstance(x, numbers.Real) for x in raw):
            raise ValueError("el reranker devolvió puntuaciones inválidas")
        vals = [float(x) for x in raw]
        if not all(math.isfinite(x) for x in vals):
            raise ValueError("el reranker devolvió puntuaciones inválidas")
        self.calls += 1
        if self.calls == 1 and not self.warmed:
            self.first_ms = ms
        else:
            if self.first_ms is None and self.warmed:
                self.first_ms = ms                           # tras `warmup` la 1.ª llamada es inferencia pura (se juzga con el presupuesto normal)
            self.next_ms.append(ms)
            self.next_count += 1
            self.next_total_ms += ms
            self.next_max_ms = max(self.next_max_ms, ms)
            self.hist[sum(1 for e in HIST_EDGES_MS if ms > e)] += 1
            self.strikes = self.strikes + 1 if ms > self.budget_next_ms else 0
            if self.strikes >= self.max_strikes:
                self.disabled_reason = (f"reranker desactivado: {self.strikes} llamadas seguidas por encima de "
                                        f"{self.budget_next_ms:.0f} ms")
        return vals

    def warmup(self, query: str = "calentamiento", texts: Sequence[str] = ("calentamiento",)) -> float:
        """Llamada de calentamiento medida APARTE (no cuenta como llamada ni como strike). Lanza si el modelo falla."""
        t0 = self._clock()
        self.predict([(query, t) for t in texts])
        self.warmup_ms = (self._clock() - t0) * 1000
        self.warmed = True
        return self.warmup_ms

    def latency(self) -> dict:
        return {"first_ms": self.first_ms, "next_ms": list(self.next_ms), "load_ms": self.load_ms, "warmup_ms": self.warmup_ms,
                "infer": {"count": self.next_count, "max_ms": self.next_max_ms,
                          "mean_ms": (self.next_total_ms / self.next_count) if self.next_count else None,
                          "hist_edges_ms": list(HIST_EDGES_MS), "hist": list(self.hist), "window": self.next_ms.maxlen},
                "first_over_budget": self.first_ms is not None and self.first_ms > self.budget_first_ms,
                "budget_first_ms": self.budget_first_ms, "budget_next_ms": self.budget_next_ms}


def load_local_reranker(lang: str = "es", *, loader: Callable[[str], Callable] | None = None,
                        find_spec: Callable[[str], object] = importlib.util.find_spec) -> tuple[CrossReranker | None, str]:
    """(reranker, motivo). Sin paquete o sin modelo en la caché local → (None, motivo): la etapa queda desactivada."""
    name = model_for(lang)
    try:
        if loader is None:
            if find_spec("sentence_transformers") is None:
                return None, "paquete sentence-transformers no instalado: reranker desactivado"

            def loader(n):                                       # noqa: E306 — solo caché local, nunca descarga
                from sentence_transformers import CrossEncoder
                m = CrossEncoder(n, local_files_only=True)
                return lambda pares: m.predict(pares)
        t0 = time.perf_counter()
        predict = loader(name)
        return CrossReranker(predict, name=name, lang=model_key_for(lang),
                             load_ms=(time.perf_counter() - t0) * 1000), ""
    except Exception as exc:                                     # noqa: BLE001 — modelo ausente, kwarg no soportado, etc.
        return None, f"modelo «{name}» no disponible en local ({type(exc).__name__}): reranker desactivado"


@dataclass
class RerankOutcome:
    order: list[int]                                   # índices de candidatos, ya recortados a `keep`
    raw_scores: dict[int, float] = field(default_factory=dict)   # puntuación CRUDA por índice (solo si se aplicó)
    applied: bool = False
    degraded: bool = False
    warning: str = ""


def rerank(query: str, texts: Sequence[str], order: list[int], reranker: CrossReranker | None, *,
           candidates: int = CANDIDATES, keep: int = KEEP, min_raw: float | None = None) -> RerankOutcome:
    """Reordena los `candidates` primeros de `order` (índices en `texts`) y conserva `keep`.
    `min_raw` filtra por puntuación CRUDA (estable entre consultas). Cualquier fallo → orden fusionado + aviso."""
    cab = list(order[:candidates])
    if reranker is None:
        return RerankOutcome(cab[:keep], warning="reranker no configurado: se devuelve el orden fusionado")
    if len(cab) < 2:
        return RerankOutcome(cab[:keep])
    try:
        raw = reranker.score(query, [texts[i] for i in cab])
    except Exception as exc:                                     # noqa: BLE001 — degradar, nunca romper la búsqueda
        return RerankOutcome(cab[:keep], applied=False, degraded=True,
                             warning=f"reranker falló ({type(exc).__name__}: {exc}); se devuelve el orden fusionado")
    puntos = dict(zip(cab, raw, strict=True))
    nuevo = sorted(cab, key=lambda i: (-puntos[i], cab.index(i)))       # estable: empate → orden fusionado
    if min_raw is not None:
        nuevo = [i for i in nuevo if puntos[i] >= min_raw]
    nuevo = nuevo[:keep]
    return RerankOutcome(nuevo, {i: puntos[i] for i in nuevo}, applied=True)


def decide_enable(base: dict, reranked: dict, tol: float = 0.0) -> dict:
    """Activar solo si NINGUNA partición empeora y alguna mejora. Se evalúan por separado (nunca mezcladas): reales,
    sintéticas (MRR@k y Recall@k) y sin-respuesta (tasa de abstención, reales y sintéticas). Una partición con datos en la
    base y sin datos tras reordenar cuenta como empeoramiento. `base`/`reranked`: informes de `retrieval_bench.run_bench`."""
    parts: dict[str, dict] = {}
    worse, better = [], []

    def cmp(name: str, a, b):
        if a is None:
            return                                            # sin datos en la base: no hay con qué comparar
        if b is None or b < a - tol:
            worse.append(name)
        elif b > a + 1e-9:
            better.append(name)
        parts[name] = {"base": a, "rerank": b}

    for g in ("real", "synthetic"):
        for m in ("mrr_at_k", "recall_at_k"):
            cmp(f"{g}.{m}", base.get(g, {}).get(m), reranked.get(g, {}).get(m))
        cmp(f"{g}.sin_respuesta", (base.get(g, {}).get("sin_respuesta") or {}).get("abstention_rate"),
            (reranked.get(g, {}).get("sin_respuesta") or {}).get("abstention_rate"))

    def pooled(rep):
        rows = [(rep[g]["n"], rep[g]["mrr_at_k"], rep[g]["recall_at_k"]) for g in ("real", "synthetic") if rep[g]["n"]]
        n = sum(r[0] for r in rows) or 1
        return (sum(r[0] * r[1] for r in rows) / n, sum(r[0] * r[2] for r in rows) / n)
    (m0, r0), (m1, r1) = pooled(base), pooled(reranked)       # solo informativo (compatibilidad); la decisión es por partición
    ok = not worse and bool(better)
    reason = ("mejora sin empeorar ninguna partición" if ok else
              f"empeora: {', '.join(worse)}" if worse else "no mejora el banco propio: etapa desactivada")
    return {"enable": ok, "mrr_base": round(m0, 4), "mrr_rerank": round(m1, 4),
            "recall_base": round(r0, 4), "recall_rerank": round(r1, 4),
            "partitions": parts, "worse": worse, "better": better, "reason": reason}
