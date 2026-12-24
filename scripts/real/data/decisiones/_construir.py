"""Construye los bancos JSON versionados desde las fuentes escritas a mano (_fuente_*.py). Uso: python3 _construir.py [--seed 20261208]
Partición «calibracion»/«test» estratificada por etiqueta y fija por semilla (≈55 % / 45 %). Los ids son estables por orden de autoría."""
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from _fuente_1 import COMPLEJIDAD, VOZ      # noqa: E402
from _fuente_2 import INYECCION, ARCHIVO    # noqa: E402
from _fuente_3 import PLAN, HERRAMIENTA     # noqa: E402

VERSION = "1.0.0"
NOMBRES = {"complejidad": COMPLEJIDAD, "voz": VOZ, "inyeccion": INYECCION, "archivo": ARCHIVO, "plan": PLAN, "herramienta": HERRAMIENTA}


def construir(seed: int) -> dict:
    out = {}
    for nombre, b in NOMBRES.items():
        ej = [dict(e) for e in b["ejemplos"]]
        for i, e in enumerate(ej):
            e["id"] = f"{nombre[:3]}-{i + 1:03d}"
            e["dificultad"] = {"f": "facil", "m": "media", "d": "dificil"}[e["dificultad"]]
        rng = random.Random(f"{seed}:{nombre}")
        por: dict[str, list] = {}
        for e in ej:
            por.setdefault(e["etiqueta_correcta"], []).append(e)
        for et in sorted(por):
            lst = por[et]
            rng.shuffle(lst)
            nc = max(1, round(len(lst) * 0.55)) if len(lst) > 1 else 1
            for k, e in enumerate(lst):
                e["particion"] = "calibracion" if k < nc else "test"
        orden = {"id", "estado", "etiqueta_correcta", "dificultad", "ambiguo", "fuera_de_ambito", "particion"}
        out[nombre] = {"nombre": nombre, "version": VERSION, "seed": seed, "decision_id": b["decision_id"], "pregunta": b["pregunta"],
                       "opciones": b["opciones"], "riesgo": b["riesgo"], "parafrasis": b["parafrasis"],
                       "ninguna": "ninguna / no sé", "ejemplos": [{k: e[k] for k in ("id", "estado", "etiqueta_correcta", "dificultad", "ambiguo", "fuera_de_ambito", "particion")} for e in ej]}
    return out


if __name__ == "__main__":
    seed = int(sys.argv[sys.argv.index("--seed") + 1]) if "--seed" in sys.argv else 20261208
    for nombre, banco in construir(seed).items():
        (HERE / f"{nombre}.json").write_text(json.dumps(banco, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        c = sum(1 for e in banco["ejemplos"] if e["particion"] == "calibracion")
        print(nombre, len(banco["ejemplos"]), "cal", c, "test", len(banco["ejemplos"]) - c)
