"""NEW-80 · ¿ayuda el mapa de temas en preguntas de DOMINIO ABIERTO? (casos `dominio_abierto` del banco P40, eval/memory_set.jsonl)

Compara, con el mismo almacén, el mismo presupuesto y el mismo lector determinista de P40 (eval/memory_eval.py):
  · busqueda   : lo que recupera la memoria híbrida (k=8)
  · busqueda+mapa : lo mismo + los demás recuerdos del TEMA del primer resultado (app.core.topic_map), recortado al presupuesto
Métricas: exactitud, tasa de recuerdos obsoletos/trampa inyectados y tokens. Criterio de adopción (ADR): solo se activaría por
defecto si mejora la exactitud SIN subir los falsos recuerdos; si no, queda opcional (apagado) y documentado.

HONESTIDAD: vectores de bolsa de palabras con hash (CI, no semánticos) y lector determinista: mide si el tema trae el hecho que
falta, no la comprensión de un modelo. Con embeddings reales el mapa usa los vectores guardados (no medido aquí).

    python -m eval.topic_map_eval [--presupuesto 800] [--out eval/results]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "backend"))
sys.path.insert(0, str(RAIZ))


async def _caso(caso: dict, presupuesto: int, tmp: Path, k: int = 8) -> dict:
    from app.core import topic_map as tm
    from eval import memory_eval as me
    s = await me._store(tmp, caso)
    try:
        res = await s.search(caso["q"], k=k)
        base = [r["content"] for r in res]
        rows = {r.id: r.content for r in s._load()["rows"]}
        mapa = tm.build(f"eval:{caso['id']}", tm.memory_items(s, "global"))
        extra = []
        if res:
            for k in tm.topic_of(mapa, f"mem:{res[0]['id']}"):
                txt = rows.get(k[4:])
                if txt and txt not in base and txt not in extra:
                    extra.append(txt)
        out = {}
        for nombre, lineas in (("busqueda", base), ("busqueda+mapa", base[:1] + extra + base[1:])):
            ctx = me._recorta(lineas, presupuesto)
            resp = me.sim_reader(caso, ctx)
            out[nombre] = {"ok": me.correcto(caso, resp), "falso": any(me._dentro(f, ctx) for f in caso["stale"] + caso["trap"]),
                           "tokens": me._tok(ctx) if ctx else 0}
        out["temas"] = len(mapa["topics"])
        return out
    finally:
        s.close()


async def run(presupuesto: int = 800, limite: int | None = None, ks: tuple[int, ...] = (1, 8)) -> dict:
    """`ks`: tamaño de la búsqueda. Con k=8 la búsqueda ya suele traerlo todo; con k=1 se ve si el tema rescata lo que falta."""
    from eval import memory_eval as me
    casos = [c for c in me.load_set() if c["cat"] == "dominio_abierto"][:limite]
    por_k, veredictos = {}, []
    with tempfile.TemporaryDirectory() as d:
        for k in ks:
            sub = Path(d) / f"k{k}"
            sub.mkdir()
            filas = [await _caso(c, presupuesto, sub, k) for c in casos]
            agg = {}
            for cfg in ("busqueda", "busqueda+mapa"):
                n = len(filas) or 1
                agg[cfg] = {"exactitud": round(sum(f[cfg]["ok"] for f in filas) / n, 3),
                            "falsos_recuerdos": round(sum(f[cfg]["falso"] for f in filas) / n, 3),
                            "tokens_medios": round(sum(f[cfg]["tokens"] for f in filas) / n, 1)}
            d_ex = round(agg["busqueda+mapa"]["exactitud"] - agg["busqueda"]["exactitud"], 3)
            d_fa = round(agg["busqueda+mapa"]["falsos_recuerdos"] - agg["busqueda"]["falsos_recuerdos"], 3)
            por_k[f"k={k}"] = {"resultados": agg, "delta_exactitud": d_ex, "delta_falsos": d_fa}
            veredictos.append(d_ex > 0 and d_fa <= 0)
    return {"source": "simulated", "date": time.strftime("%Y-%m-%d %H:%M"), "casos": len(casos), "presupuesto": presupuesto,
            "por_k": por_k, "veredicto": "adoptar por defecto" if veredictos and all(veredictos) else "no aporta: queda opcional (apagado)",
            "nota": "vectores hash + lector determinista (P40): mide recuperación, no comprensión"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--presupuesto", type=int, default=800)
    ap.add_argument("--out", default=str(RAIZ / "eval" / "results"))
    a = ap.parse_args(argv)
    rep = asyncio.run(run(a.presupuesto))
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    p = out / f"topic-map-eval-{time.strftime('%Y%m%d-%H%M%S')}.json"
    p.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    print(p)
    print(json.dumps({k: rep[k] for k in ("por_k", "veredicto")}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
