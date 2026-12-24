"""eval/std/registry.py — registro MÍNIMO de suites/benchmarks del marcador de escala (lote BENCH-ESCALA).

Cada entrada declara qué mide, con qué métrica y método, cuántos ítems usa en cada perfil de tiempo (rápido/estándar/completo),
su coste estimado y si entra en «rápido» por defecto. Lo usan `python -m eval.std` (ejecutar), `eval/scorecard.py` (marcador)
y, cuando exista su punto de registro, `eval/harness_multi.py`.

INTEGRACIÓN con eval/harness_multi: NO se hace desde aquí. Se usa su punto de registro único
(`eval.harness_perfiles.registrar_suite`, ver eval/README-harness-multi.md) desde `eval/std/puente_harness.py`. Este módulo es solo el
catálogo interno de `python -m eval.std` y del marcador.

Coste: `seg_por_item` es una HIPÓTESIS para un modelo de 7–14 B cuantizado en un Mac M-series de 48 GB (≈25–40 tok/s de
generación); se recalibra con `segundos` de una ejecución real (`python -m eval.std --plan` lo muestra por perfil).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

PERFILES = ("rapido", "estandar", "completo")


@dataclass
class Benchmark:
    id: str
    nombre: str
    seccion: str                         # "publica" | "andromeda"
    familia: str
    metrica: str
    metodo: str
    items: dict                          # {"rapido": n|0, "estandar": n, "completo": n|None(=todos)}
    seg_por_item: float
    en_rapido: bool = False
    opcional: bool = False               # pesado (Docker, horas): apagado por defecto, solo con --incluir
    requiere: tuple = ()                 # "docker" | "vision" | "externo:<cli>" | "dataset"
    datasets: tuple = ()                 # ids de eval/std/datasets.CATALOGO
    ejecutar: Callable[[Any], dict] | None = None
    aviso: str = ""
    extra: dict = field(default_factory=dict)

    def n(self, perfil: str) -> int | None:
        if perfil == "rapido" and not self.en_rapido:
            return 0
        return self.items.get(perfil, 0)

    def ficha(self) -> dict:
        return {"id": self.id, "nombre": self.nombre, "seccion": self.seccion, "familia": self.familia, "metrica": self.metrica,
                "metodo": self.metodo, "items": dict(self.items), "seg_por_item": self.seg_por_item, "en_rapido": self.en_rapido,
                "opcional": self.opcional, "requiere": list(self.requiere), "datasets": list(self.datasets), "aviso": self.aviso}


REGISTRO: dict[str, Benchmark] = {}


def registrar(b: Benchmark) -> Benchmark:
    if b.seccion not in ("publica", "andromeda"):
        raise ValueError(f"sección desconocida: {b.seccion}")
    if set(b.items) - set(PERFILES):
        raise ValueError(f"{b.id}: perfiles válidos {PERFILES}")
    REGISTRO[b.id] = b
    return b


def cargar_todo() -> dict[str, Benchmark]:
    """Importa los módulos que registran (idempotente)."""
    from eval.std import runners  # noqa: F401
    from eval import andromeda_suites  # noqa: F401
    return REGISTRO


def plan(perfil: str, ids: list[str] | None = None, *, incluir: list[str] | None = None) -> list[dict]:
    """Qué se ejecuta en `perfil`, cuántos ítems y coste estimado. Los opcionales solo si se nombran en `incluir` o `ids`."""
    if perfil not in PERFILES:
        raise ValueError(f"perfil: uno de {PERFILES}")
    cargar_todo()
    pedidos = set(ids or [])
    incluir = set(incluir or []) | pedidos
    out = []
    for b in REGISTRO.values():
        if pedidos and b.id not in pedidos:
            continue
        if b.opcional and b.id not in incluir:
            continue
        n = b.items.get(perfil, 0) if (pedidos or b.opcional) else b.n(perfil)
        if n == 0:
            continue
        out.append({"id": b.id, "n": n, "coste_s": None if n is None else round(n * b.seg_por_item), "opcional": b.opcional})
    return out


def para_harness_multi() -> dict[str, Benchmark]:
    """Catálogo completo (informativo). El registro real en harness_multi lo hace eval/std/puente_harness.py."""
    return dict(cargar_todo())
