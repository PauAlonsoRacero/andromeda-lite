"""eval/sensitivity.py — DC-05: robustez de una decisión cerrada al ORDEN de las opciones y a la REDACCIÓN de la pregunta.

Evalúa cada caso con varios órdenes (identidad, inverso, rotaciones y permutaciones sembradas) y redacciones, y mide cuánto cambia la
opción elegida (comparada por CONTENIDO, no por etiqueta). Una decisión que cambia más del margen NO se automatiza: `automatizable`
es False y `puede_automatizar()` lo respeta (sin informe medido tampoco se automatiza). Más de ~20 opciones exigen jerarquía
(`core.decide.decide_jerarquico`). Solo stdlib; el modelo entra por `decide_fn` (en tests, un proveedor falso). Experimental/informativo.
"""
from __future__ import annotations

import json
import math
import random
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Awaitable, Callable

from app.core import decide as D

MARGEN_DEFECTO = 0.10           # fracción máxima de ejecuciones que pueden discrepar de la opción modal
MIN_CASOS = 5
DecideFn = Callable[[str, str, list[str], str], Awaitable[dict]]


def ordenes(opciones: list[str], n: int, seed: int = 0) -> list[list[str]]:
    """Hasta n órdenes distintos y deterministas: identidad, inverso, rotaciones, luego permutaciones sembradas."""
    base = list(opciones)
    out: list[list[str]] = []

    def add(o: list[str]) -> None:
        if o not in out and len(out) < n:
            out.append(o)

    add(base)
    add(base[::-1])
    for k in range(1, len(base)):
        add(base[k:] + base[:k])
    rng = random.Random(seed)
    objetivo = min(n, math.factorial(len(base)))
    intentos = 0
    while len(out) < objetivo and intentos < 100 * n:
        p = base[:]
        rng.shuffle(p)
        add(p)
        intentos += 1
    return out


async def evaluar_caso(caso: dict, decide_fn: DecideFn, riesgo: str = "medio", n_ordenes: int = 6,
                       redacciones: list[str] | None = None, seed: int = 0) -> dict:
    opciones = list(caso["opciones"])
    preguntas = [caso["pregunta"]] + list(redacciones or caso.get("redacciones") or [])
    elegidas: list[str] = []
    prob_modal: list[float] = []
    primera = 0
    corridas = 0
    for ord_ in ordenes(opciones, n_ordenes, seed):
        for q in preguntas:
            r = await decide_fn(caso.get("estado", ""), q, ord_, riesgo)
            e = r["opcion"]
            elegidas.append(e)
            corridas += 1
            if e == ord_[0]:
                primera += 1
            prob_modal.append(float((r.get("probabilidades") or {}).get(e, float("nan"))))
    cuenta = Counter(elegidas)
    modal, n_modal = cuenta.most_common(1)[0]
    probs = [p for e, p in zip(elegidas, prob_modal, strict=True) if e == modal and p == p]
    return {"corridas": corridas, "modal": modal, "discrepancia": round(1 - n_modal / corridas, 6),
            "reparto": dict(cuenta), "rango_prob_modal": round(max(probs) - min(probs), 6) if probs else None,
            "sesgo_primera_opcion": round(primera / corridas, 6), "esperada": caso.get("esperada"),
            "modal_correcta": (modal == caso["esperada"]) if caso.get("esperada") is not None else None}


async def evaluar_sensibilidad(decision_id: str, casos: list[dict], decide_fn: DecideFn, *, riesgo: str = "medio", n_ordenes: int = 6,
                               margen: float = MARGEN_DEFECTO, min_casos: int = MIN_CASOS, seed: int = 0) -> dict:
    """Informe de sensibilidad por decisión. `automatizable` exige: ≥min_casos casos, ≤20 opciones por caso y discrepancia máxima ≤ margen."""
    res = [await evaluar_caso(c, decide_fn, riesgo, n_ordenes, None, seed + i) for i, c in enumerate(casos)]
    max_n = max((len(c["opciones"]) for c in casos), default=0)
    peor = max((r["discrepancia"] for r in res), default=1.0)
    media = sum(r["discrepancia"] for r in res) / len(res) if res else 1.0
    motivos = []
    if len(casos) < min_casos:
        motivos.append(f"pocos casos ({len(casos)} < {min_casos})")
    if max_n > D.MAX_PLANAS:
        motivos.append(f"{max_n} opciones > {D.MAX_PLANAS}: exige jerarquía")
    if peor > margen:
        motivos.append(f"discrepancia máxima {peor:.2f} > margen {margen:.2f}")
    return {"decision_id": decision_id, "n_casos": len(casos), "n_ordenes": n_ordenes, "margen": margen, "discrepancia_max": round(peor, 6),
            "discrepancia_media": round(media, 6), "max_opciones": max_n, "exige_jerarquia": max_n > D.MAX_PLANAS,
            "automatizable": not motivos, "motivos": motivos, "casos": res, "creado": round(time.time(), 3),
            "marca": "medido"}


def informe_markdown(informes: list[dict]) -> str:
    f = ["| decisión | casos | opciones máx. | discrepancia máx. | media | automatizable | motivos |", "|---|---|---|---|---|---|---|"]
    for r in informes:
        f.append(f"| `{r['decision_id']}` | {r['n_casos']} | {r['max_opciones']} | {r['discrepancia_max']:.2f} | {r['discrepancia_media']:.2f} | "
                 f"{'sí' if r['automatizable'] else 'NO'} | {'; '.join(r['motivos']) or '—'} |")
    return "\n".join(f) + "\n"


class SensitivityStore:
    def __init__(self, path: str | Path | None = None):
        self._path = Path(path) if path else None
        self._lock = threading.RLock()

    @property
    def path(self) -> Path:
        if self._path is None:
            from app.platform_support import paths
            self._path = paths.data_dir() / "decide_sensibilidad.json"
        return self._path

    def _leer(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def guardar(self, informe: dict) -> None:
        with self._lock:
            d = self._leer()
            d[informe["decision_id"]] = informe
            self.path.parent.mkdir(parents=True, exist_ok=True)
            from app.platform_support.fsutil import atomic_write_json
            atomic_write_json(self.path, d, ensure_ascii=False, indent=1)

    def obtener(self, decision_id: str) -> dict | None:
        return self._leer().get(decision_id)

    def listar(self) -> list[dict]:
        return [{k: v for k, v in r.items() if k != "casos"} for r in self._leer().values()]


def puede_automatizar(decision_id: str, store: SensitivityStore | None = None) -> bool:
    """False si la decisión no está medida, cambia más del margen, o es de permisos (nunca se automatiza con un modelo)."""
    from app.core import decision_registry as reg
    if reg.es_decision_de_permisos(decision_id):
        return False
    inf = (store or SensitivityStore()).obtener(decision_id)
    return bool(inf and inf.get("automatizable"))
