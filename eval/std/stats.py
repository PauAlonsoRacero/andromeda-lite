"""eval/std/stats.py — intervalos de confianza y muestras FIJAS y reproducibles (lote BENCH-ESCALA).

· `wilson(k, n)`: IC 95 % de Wilson para una proporción (aciertos/ítems). Es el que se usa para casi todo (acierto 0/1 por ítem).
· `bootstrap_media(xs)`: IC 95 % percentil con semilla fija para puntuaciones no binarias (p. ej. recompensa media).
· `muestra_fija(items, n, sal)`: orden por sha256(sal + id) → los n primeros. Mismo n ⇒ mismos ítems en cualquier equipo; un n
  mayor CONTIENE al menor (prefijo), así «rápido» ⊂ «estándar» ⊂ «completo». Con `estrato` reparte por turnos entre estratos
  (p. ej. las 14 materias de MMLU-Pro) para que una muestra pequeña no quede sesgada a una sola.

Qué NO mide el IC: solo el error por MUESTREO de ítems. No incluye la variación entre repeticiones del modelo (temperatura) ni las
diferencias de plantilla/cuantización frente a lo publicado (eso va en `avisos`).
"""
from __future__ import annotations

import hashlib
import math
import random
from typing import Callable, Iterable

Z95 = 1.959963984540054


def wilson(k: int, n: int, z: float = Z95) -> tuple[float | None, float | None]:
    if n <= 0:
        return None, None
    p = k / n
    den = 1 + z * z / n
    centro = (p + z * z / (2 * n)) / den
    medio = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return round(max(0.0, centro - medio), 4), round(min(1.0, centro + medio), 4)


def bootstrap_media(xs: list[float], b: int = 2000, semilla: int = 20261125) -> tuple[float | None, float | None]:
    if not xs:
        return None, None
    rng = random.Random(semilla)
    n = len(xs)
    medias = sorted(sum(xs[rng.randrange(n)] for _ in range(n)) / n for _ in range(b))
    return round(medias[int(0.025 * b)], 4), round(medias[min(b - 1, int(0.975 * b))], 4)


def resumen_binario(aciertos: Iterable[bool]) -> dict:
    a = [bool(x) for x in aciertos]
    k, n = sum(a), len(a)
    lo, hi = wilson(k, n)
    return {"aciertos": k, "n": n, "puntuacion": round(k / n, 4) if n else None, "ic95": [lo, hi], "ic_metodo": "wilson"}


def resumen_continuo(xs: list[float]) -> dict:
    lo, hi = bootstrap_media(xs)
    return {"n": len(xs), "puntuacion": round(sum(xs) / len(xs), 4) if xs else None, "ic95": [lo, hi],
            "ic_metodo": "bootstrap percentil (2000, semilla fija)"}


def _h(sal: str, ident: str) -> str:
    return hashlib.sha256(f"{sal}\x00{ident}".encode()).hexdigest()


def muestra_fija(items: list[dict], n: int | None, sal: str, *, ident: Callable[[dict], str] = lambda x: str(x["id"]),
                 estrato: Callable[[dict], str] | None = None) -> list[dict]:
    """n=None o n ≥ len(items) ⇒ todos (en orden estable). Sin estratos: prefijo del orden por hash."""
    orden = sorted(items, key=lambda x: _h(sal, ident(x)))
    if n is None or n >= len(orden):
        return orden
    if estrato is None:
        return orden[:n]
    grupos: dict[str, list[dict]] = {}
    for x in orden:
        grupos.setdefault(estrato(x), []).append(x)
    claves = sorted(grupos)
    out, i = [], 0
    while len(out) < n:                       # turno rotatorio: estable y prefijo-compatible para el mismo conjunto de estratos
        for c in claves:
            if i < len(grupos[c]) and len(out) < n:
                out.append(grupos[c][i])
        i += 1
    return out
