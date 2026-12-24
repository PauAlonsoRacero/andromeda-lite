"""difficulty.py — dificultad 0–1: reglas léxicas (las de v1) + kNN contra ejemplos etiquetados (P23).

kNN por similitud de palabras (sin dependencias). Con `embed` (provider.embed con caché) se usa el coseno de embeddings;
si falla o no hay, se degrada a las reglas léxicas y al kNN léxico.
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter
from pathlib import Path

from app.platform_support.paths import bundle_config

RAIZ = bundle_config().parent
EJEMPLOS = (RAIZ / "eval" / "routing_dataset.jsonl", RAIZ / "config" / "routing_examples.jsonl")
_TIER = {1: 0.1, 2: 0.36, 3: 0.58, 4: 0.85}
_EX: list[tuple[Counter, float]] | None = None
_EX_FIRMA: tuple | None = None


def _bow(t: str) -> Counter:
    return Counter(w for w in re.findall(r"\w{3,}", (t or "").lower()))


def _cos(a: Counter, b: Counter) -> float:
    num = sum(a[k] * b[k] for k in a if k in b)
    den = math.sqrt(sum(v * v for v in a.values())) * math.sqrt(sum(v * v for v in b.values()))
    return num / den if den else 0.0


def _firma_ejemplos() -> tuple:
    """AME-012: (ruta, mtime_ns, tamaño) de cada fichero de ejemplos; None si no existe. Cambia al editar/crear/borrar."""
    out = []
    for p in EJEMPLOS:
        try:
            st = p.stat()
            out.append((str(p), st.st_mtime_ns, st.st_size))
        except OSError:
            out.append((str(p), None, None))
    return tuple(out)


def _ejemplos() -> list[tuple[Counter, float]]:
    global _EX, _EX_FIRMA
    firma = _firma_ejemplos()
    if _EX is None or firma != _EX_FIRMA:                # invalida la caché si los ejemplos cambiaron en disco
        _EX_FIRMA = firma
        _EX = []
        for p in EJEMPLOS:
            try:
                for linea in p.read_text(encoding="utf-8").splitlines():
                    if linea.strip():
                        d = json.loads(linea)
                        score = d.get("difficulty")
                        if score is None:
                            score = _TIER.get(int(d.get("tier_max", 2)), 0.36)
                        _EX.append((_bow(d["prompt"]), float(score)))
            except (OSError, ValueError, KeyError):
                continue
    return _EX


def knn(prompt: str, k: int = 5) -> tuple[float | None, float]:
    """(dificultad media de los k vecinos, similitud máxima). None si no hay vecinos parecidos."""
    q = _bow(prompt)
    sims = sorted(((_cos(q, b), s) for b, s in _ejemplos()), reverse=True)[:k]
    sims = [(c, s) for c, s in sims if c > 0.2]
    if not sims:
        return None, 0.0
    peso = sum(c for c, _ in sims)
    return sum(c * s for c, s in sims) / peso, sims[0][0]


def score(prompt: str) -> tuple[float, str]:
    from app.core.linear_orchestrator import _complexity_score
    lex = _complexity_score(prompt)
    vec, sim = knn(prompt)
    if vec is None:
        return lex, f"léxico {lex:.2f}"
    peso = min(0.5, sim)                         # cuanto más parecido el vecino, más pesa
    return round((1 - peso) * lex + peso * vec, 3), f"léxico {lex:.2f} · vecinos {vec:.2f} (sim {sim:.2f})"
