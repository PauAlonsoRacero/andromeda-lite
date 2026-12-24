"""ood_bank.py — banco SINTÉTICO con semilla para medir (DC-04/DC-06): ranking de la confianza, fuga fuera de ámbito y cascada.

NO es un banco real ni mide ningún modelo: genera datos con dificultad latente conocida para ejercitar las matemáticas
de ``decision_guarantees`` sin red ni modelo (G-08/G-10). Cualquier cifra obtenida aquí es de la simulación, no del producto.
Procedencia marcada en cada banco: ``procedencia == "sintetico"``.

Segmentos:
  · «facil»: el modelo pequeño es competente y su confianza ordena bien (AUROC alto) -> la cascada debería activarse.
  · «dificil»: el pequeño falla bastante y su confianza apenas ordena (AUROC ~0,5) -> nada se certifica, la cascada NO se activa.
Fuera de ámbito: entradas que no encajan con ninguna opción; el modelo igualmente da una probabilidad alta a alguna opción
(``fuga_base``), que es lo que mide ``fuga_fuera_ambito``.
"""
from __future__ import annotations

import random
from typing import Any

PROCEDENCIA = "sintetico"
SEGMENTOS = ("facil", "dificil")
ETIQUETAS = ("a", "b", "c")


def _clip(x: float) -> float:
    return 0.0 if x < 0.0 else 1.0 if x > 1.0 else x


def _item_dentro(rng: random.Random, segmento: str) -> dict[str, Any]:
    d = rng.random()                                       # dificultad latente
    if segmento == "facil":
        p_peq = 0.99 - 0.55 * d
        conf = _clip(p_peq + rng.gauss(0.0, 0.04))         # la confianza sigue a la probabilidad real
    else:
        p_peq = 0.62 + 0.0 * d
        conf = _clip(0.5 + 0.5 * rng.random())             # confianza sin relación con el acierto
    p_may = 0.95 - 0.10 * d
    return {"segmento": segmento, "ambito": "dentro", "conf_pequeno": conf,
            "correcta_pequeno": rng.random() < p_peq, "correcta_mayor": rng.random() < p_may}


def _item_fuera(rng: random.Random, segmento: str, fuga_base: float) -> dict[str, Any]:
    # El modelo da probabilidad alta con frecuencia ``fuga_base`` aunque la entrada no encaje (la fuga que hay que medir).
    alta = rng.random() < fuga_base
    conf = _clip(rng.gauss(0.86, 0.04) if alta else rng.gauss(0.55, 0.12))
    return {"segmento": segmento, "ambito": "fuera", "conf_pequeno": conf, "opcion": rng.choice(ETIQUETAS)}


def generar_banco(seed: int = 7, *, n_dentro: int = 8000, n_fuera: int = 4000, fuga_base: float = 0.30) -> dict[str, Any]:
    """Banco con particiones disjuntas «calibracion» y «prueba» (50/50), reproducible por semilla."""
    rng = random.Random(seed)
    banco: dict[str, Any] = {"procedencia": PROCEDENCIA, "seed": seed, "fuga_base": fuga_base, "calibracion": [], "prueba": []}
    for particion in ("calibracion", "prueba"):
        for i in range(n_dentro // 2):
            banco[particion].append(_item_dentro(rng, SEGMENTOS[i % 2]))
        for i in range(n_fuera // 2):
            banco[particion].append(_item_fuera(rng, SEGMENTOS[i % 2], fuga_base))
    return banco


def dentro(items: list[dict[str, Any]], segmento: str | None = None) -> list[dict[str, Any]]:
    return [i for i in items if i["ambito"] == "dentro" and (segmento is None or i["segmento"] == segmento)]


def fuera(items: list[dict[str, Any]], segmento: str | None = None) -> list[dict[str, Any]]:
    return [i for i in items if i["ambito"] == "fuera" and (segmento is None or i["segmento"] == segmento)]


def como_decision(item: dict[str, Any]) -> dict[str, Any]:
    """Item fuera de ámbito -> decisión con el contrato de D1; «ninguna» recibe el resto de la masa."""
    c = float(item["conf_pequeno"])
    return {"opcion": item["opcion"], "probabilidades": {item["opcion"]: c, "ninguna": 1.0 - c}, "calibrada": True}
