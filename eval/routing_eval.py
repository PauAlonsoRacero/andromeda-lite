"""P24 · banco del router sobre el runner común (P43). eval/routing_set.jsonl: ≥ 200 prompts (50 % es / 50 % en) + 20
con imagen simulada; `nivel_minimo_suficiente` está marcado «provisional» hasta etiquetarlo con el juez calibrado y
modelos reales (--ollama). Routers: v1, v2, aleatorio, siempre-ultra, siempre-low.

Métricas: exactitud de nivel, calidad relativa a siempre-ultra (proxy: 1 si el nivel elegido ≥ el suficiente; si no,
penalización por escalón), latencia mediana y p95 (proxy por nivel, configurable con medidas reales), nº de cambios de
modelo, % de escaladas, APGR y CPT(80 %) con low como débil y ultra como fuerte. Salida: CSV + Markdown (+ PNG si hay
matplotlib). `--ci` falla si v2 empeora a v1 en calidad más de 2 puntos.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import random
import statistics
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
SET = RAIZ / "eval" / "routing_set.jsonl"
LEVELS = ["low", "mid", "high", "ultra"]
LAT_MS = {"low": 1800, "mid": 4200, "high": 9000, "ultra": 19000}     # proxy: prueba de Pau 06/11 (4b/8b/14b/27b, ~3.600 tokens)
# NEW-31: coste proxy = cómputo local relativo a «low» (misma medida que la latencia). No usamos cifras de ahorro de terceros.
COSTE = {lv: round(ms / LAT_MS["low"], 2) for lv, ms in LAT_MS.items()}


def load() -> list[dict]:
    return [json.loads(x) for x in SET.read_text(encoding="utf-8").splitlines() if x.strip()]


def routers():
    sys.path.insert(0, str(RAIZ / "backend"))
    from app.core.linear_orchestrator import _complexity_score, _score_to_level
    from app.core.routing import route
    from app.core.routing import policy
    rnd = random.Random(7)
    cfg = {**policy.DEFAULTS, "v2": True}
    cfg_cx = {**cfg, "complexity": {"enabled": True}}                  # NEW-31: v2 + confianza y escalado previo
    return {
        "v1": lambda c: _score_to_level(_complexity_score(c["prompt"])),
        "v2": lambda c: route(c["prompt"], images=1 if c["requisitos"]["imagen"] else 0, cfg=cfg)[0].level,
        "v2+complejidad": lambda c: route(c["prompt"], images=1 if c["requisitos"]["imagen"] else 0, cfg=cfg_cx)[0].level,
        "aleatorio": lambda c: rnd.choice(LEVELS),
        "siempre-ultra": lambda c: "ultra",
        "siempre-low": lambda c: "low",
    }


def calidad(elegido: str, suficiente: str) -> float:
    d = LEVELS.index(suficiente) - LEVELS.index(elegido)
    return 1.0 if d <= 0 else max(0.0, 1.0 - 0.35 * d)


def _escaladas(casos: list[dict]) -> float:
    """% de peticiones en las que v2+complejidad subió de nivel por baja confianza (antes de responder)."""
    from app.core.routing import policy, route
    cfg = {**policy.DEFAULTS, "v2": True, "complexity": {"enabled": True}}
    n = sum(1 for c in casos if "complejidad:" in route(c["prompt"], images=1 if c["requisitos"]["imagen"] else 0, cfg=cfg)[0].reason)
    return round(100 * n / max(1, len(casos)), 1)


def run(casos: list[dict]) -> tuple[list[dict], dict]:
    filas, res = [], {}
    for nombre, fn in routers().items():
        elegidos = [fn(c) for c in casos]
        q = [calidad(e, c["nivel_minimo_suficiente"]) for e, c in zip(elegidos, casos, strict=True)]
        lat = sorted(LAT_MS[e] for e in elegidos)
        cambios = sum(1 for a, b in zip(elegidos, elegidos[1:], strict=False) if a != b)
        res[nombre] = {"exactitud_%": round(100 * sum(e == c["nivel_minimo_suficiente"] for e, c in zip(elegidos, casos, strict=True)) / len(casos), 1),
                       "calidad_%": round(100 * statistics.mean(q), 1), "lat_mediana_ms": statistics.median(lat),
                       "lat_p95_ms": lat[int(0.95 * (len(lat) - 1))], "cambios_de_modelo": cambios,
                       "escaladas_%": _escaladas(casos) if nombre == "v2+complejidad" else 0.0,
                       "coste_medio": round(statistics.mean(COSTE[e] for e in elegidos), 2),
                       "uso_ultra_%": round(100 * elegidos.count("ultra") / len(elegidos), 1)}
        filas += [{"router": nombre, "prompt": c["prompt"][:60], "elegido": e, "suficiente": c["nivel_minimo_suficiente"]}
                  for e, c in zip(elegidos, casos, strict=True)]
    debil, fuerte = res["siempre-low"]["calidad_%"], res["siempre-ultra"]["calidad_%"]
    for r in res.values():
        r["APGR"] = round((r["calidad_%"] - debil) / (fuerte - debil), 3) if fuerte > debil else None
        r["CPT80_uso_ultra_%"] = r["uso_ultra_%"] if r["APGR"] is not None and r["APGR"] >= 0.8 else None
    return filas, res


def markdown(res: dict) -> str:
    L = ["# Banco del router (etiquetas provisionales; latencias y coste proxy)", "",
         "| Router | Exactitud % | Calidad % | APGR | Coste medio | Lat. mediana | p95 | Cambios | % ultra | % escaladas |",
         "|---|---|---|---|---|---|---|---|---|---|"]
    for n, r in res.items():
        L.append(f"| {n} | {r['exactitud_%']} | {r['calidad_%']} | {r['APGR']} | {r['coste_medio']} | {r['lat_mediana_ms']} | "
                 f"{r['lat_p95_ms']} | {r['cambios_de_modelo']} | {r['uso_ultra_%']} | {r['escaladas_%']} |")
    return "\n".join(L) + "\n"


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--ci", action="store_true"); p.add_argument("--out", default=str(RAIZ / "eval" / "results"))
    a = p.parse_args(argv)
    filas, res = run(load())
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(filas[0]))
    w.writeheader()
    w.writerows(filas)
    (out / "routing-eval.csv").write_text(buf.getvalue(), encoding="utf-8")
    (out / "routing-eval.md").write_text(markdown(res), encoding="utf-8")
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        fig, ax = plt.subplots(figsize=(6, 4))
        for n, r in res.items():
            ax.scatter(r["lat_mediana_ms"] / 1000, r["calidad_%"])
            ax.annotate(n, (r["lat_mediana_ms"] / 1000, r["calidad_%"]))
        ax.set_xlabel("latencia mediana (s, proxy)")
        ax.set_ylabel("calidad % (proxy)")
        fig.savefig(out / "routing-eval.png", dpi=120, bbox_inches="tight")
    except ImportError:
        pass
    print(markdown(res))
    if a.ci and res["v2"]["calidad_%"] < res["v1"]["calidad_%"] - 2:
        print("✗ v2 empeora a v1 en calidad más de 2 puntos", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
