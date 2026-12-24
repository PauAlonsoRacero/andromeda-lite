"""eval/std/puente_harness.py — registra los benchmarks públicos ÍTEM A ÍTEM en `eval.harness_multi` a través de su punto de
registro único (`eval.harness_perfiles.registrar_suite`, documentado en eval/README-harness-multi.md por el lote BANCO-RAPIDO).

Suites `std_<id>` (mmlu_pro, gpqa_diamond, arc_challenge, gsm8k, math500, aime, ifeval, bfcl): misma plantilla y mismo puntuador
oficial que `python -m eval.std`, pero con el subconjunto, la concurrencia, la caché y la telemetría de harness_multi. Sin datasets
descargados la suite carga 0 ítems (y `python -m eval.std` dice «no disponible: ejecuta descargar-benchmarks»).
Las de código (sandbox), NIAH, MMMU, externos y las suites de Andromeda (varios pasos por caso) se ejecutan con `python -m eval.std`.
"""
from __future__ import annotations

from eval.std import datasets as D
from eval.std import runners as RU
from eval.std.registry import REGISTRO

_CACHE: dict = {}
DATASET = {"mmlu_pro": "mmlu_pro", "gpqa_diamond": "gpqa", "arc_challenge": "arc_challenge", "gsm8k": "gsm8k", "math500": "math500",
           "aime": "aime", "ifeval": "ifeval", "bfcl": "bfcl"}


def _spec(bid: str):
    if bid not in _CACHE:
        _CACHE[bid] = RU.SPECS[bid](RU.Ctx(modelo="", chat=None))
    return _CACHE[bid]


def cargar_de(bid: str):
    def cargar() -> list[dict]:
        s = _spec(bid)
        if isinstance(s, D.NoDisponible):
            return []
        return [{**x, "id": str(x["id"])} for x in s.items]
    return cargar


def unidad_de(bid: str):
    async def unidad(item, chat, *, modelo, tool_mode, temperatura, rep) -> dict:
        s = _spec(bid)
        msgs, opts = s.preparar(item)
        r = await chat(msgs, opts)
        p = s.puntuar(item, r)
        return {"exito": bool(p.get("ok")), "detalle": {k: v for k, v in p.items() if k != "ok" and not isinstance(v, str)}}
    return unidad


def registrar() -> list[str]:
    try:
        from eval.harness_perfiles import registrar_suite
    except ImportError:                               # banco sin punto de registro: nada que hacer
        return []
    hechas = []
    for bid, ds in DATASET.items():
        st = D.estado(ds)
        registrar_suite(f"std_{bid}", cargar=cargar_de(bid), unidad=unidad_de(bid), version=f"{bid}:{st.get('huella') or 'sin-datos'}",
                        concurrente=True, por_modo=False, coste_s=REGISTRO[bid].seg_por_item if bid in REGISTRO else 10.0,
                        descripcion=f"{bid} (escala pública, BENCH-ESCALA)")
        hechas.append(f"std_{bid}")
    return hechas
