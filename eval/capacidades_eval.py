#!/usr/bin/env python3
"""eval/capacidades_eval.py — Evaluación REPRODUCIBLE del enrutado de capacidades (parte «ruta», sin modelo de chat).

  python -m eval.capacidades_eval --ollama http://127.0.0.1:11434          # BM25 + cada modelo de embeddings instalado
  python -m eval.capacidades_eval --sin-ollama                              # solo BM25 (sin red, para CI)
  python -m eval.capacidades_eval --comparar eval/results/capacidades-ruta-20261205.json   # deltas frente a otra ejecución
  python -m eval.capacidades_eval --puerta                                  # sale con 1 si BM25 cae bajo el suelo de eval/baselines

Escribe eval/results/capacidades-ruta-<fecha>.{json,md}. La parte con el modelo (A/B con y sin enrutador) va por
`python -m eval.std --models <m> --bench capacidades_agente` (lo lanza `evaluar-capacidades.command`).
El banco es fijo y lleva huella: si cambia, las cifras NO son comparables con ejecuciones anteriores (el informe lo avisa).
"""
from __future__ import annotations

import argparse
import asyncio
import glob
import json
import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
for _p in (RAIZ, RAIZ / "backend"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

RESULTADOS = RAIZ / "eval" / "results"
SUELO = RAIZ / "eval" / "baselines" / "capacidades-suelo.json"


def _pct(x) -> str:
    return "—" if x is None else f"{x:.0%}"


def md(res: dict, deltas: list[str]) -> str:
    from eval.andromeda_suites import capacidades as C
    L = ["# Enrutado de capacidades · evaluación", "",
         f"- Banco v{res['banco']['version']} · huella `{res['banco']['huella']}` · {res['banco']['casos']} casos (se informa la partición TEST)",
         f"- Skills en el registro: {res['skills_en_registro']} · determinista (BM25 dos veces): {'sí' if res['determinista_bm25'] else '**NO**'}",
         f"- Mejor configuración (top-1 en «todas», desempate por latencia): **{res['mejor']}**", ""]
    for a in res["avisos"]:
        L.append(f"> {a}")
    L += ["", "| configuración | registro | n | decisión | top-1 | top-3 | recall K | «ninguna» | ruta equivocada | p50 ms | p95 ms | indexado s |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for t in C._tabla(res):
        L.append(f"| {t['config']} | {t['registro']} | {t['n']} | {_pct(t['decision'])} | {_pct(t['top1'])} | {_pct(t['top3'])} | {_pct(t['recall'])} | "
                 f"{_pct(t['ninguna'])} | {_pct(t['ruta_equivocada'])} | {t['p50_ms']} | {t['p95_ms']} | {t['indexado_s']} |")
    if deltas:
        L += ["", "## Cambios frente a la ejecución anterior", *deltas]
    cals = {n: c for n, c in res["configuraciones"].items() if c.get("calibracion_info")}
    if cals:
        L += ["", "## Umbrales calibrados por embedder (partición de calibración; el resultado se mide en TEST)", "",
              "| embedder | base | low / medium / high / destructive | n calibración | decisión cal. | equivocada cal. |", "|---|---|---|---|---|---|"]
        for n, c in cals.items():
            i, u = c["calibracion_info"], c["umbrales"]
            L.append(f"| {n.removesuffix('+cal')} | {i['base']:.2f} | {u['low']} / {u['medium']} / {u['high']} / {u['destructive']}{' · margen ' + str(u['margin']) if u.get('margin') else ''} | {i['n']} | "
                     f"{_pct(i['ok_calibracion'])} | {_pct(i['equivocada_calibracion'])} |")
        L.append("")
        L.append("> Con pocos casos de calibración el umbral es orientativo: compara siempre la fila «+cal» con la de defecto en TEST.")
    mejor = res["configuraciones"][res["mejor"]]["produccion"]["fallos"]
    L += ["", f"## Fallos de «{res['mejor']}» en producción (partición test)", ""]
    L += [f"- `{f['id']}`: «{f['query']}» → esperada `{f['esperada']}`, elegida `{f['elegida']}` ({f['outcome']}). {f['motivo']}" for f in mejor] or ["- ninguno"]
    return "\n".join(L) + "\n"


def umbrales_json(res: dict) -> dict:
    """Formato que lee `CapabilityHub.thresholds()`: {"by_embedder": {clave del embedder: {riesgo: umbral}}}."""
    return {"by_embedder": {c["clave_embedder"]: c["umbrales"] for c in res["configuraciones"].values() if c.get("clave_embedder")}}


def comparar(res: dict, previo: dict) -> list[str]:
    from eval.andromeda_suites import capacidades as C
    out = []
    if previo.get("banco", {}).get("huella") != res["banco"]["huella"]:
        out.append(f"- ⚠ el banco cambió ({previo.get('banco', {}).get('huella')} → {res['banco']['huella']}): las cifras NO son comparables.")
    ant = {(t["config"], t["registro"]): t for t in C._tabla(previo)}
    for t in C._tabla(res):
        a = ant.get((t["config"], t["registro"]))
        if not a:
            out.append(f"- {t['config']}/{t['registro']}: configuración nueva (top-1 {_pct(t['top1'])}).")
            continue
        d = (t["top1"] or 0) - (a["top1"] or 0)
        if abs(d) >= 0.005 or t["p95_ms"] != a["p95_ms"]:
            out.append(f"- {t['config']}/{t['registro']}: top-1 {_pct(a['top1'])} → {_pct(t['top1'])} ({d:+.1%}) · ninguna {_pct(a['ninguna'])} → "
                       f"{_pct(t['ninguna'])} · p95 {a['p95_ms']} → {t['p95_ms']} ms")
    return out or ["- sin cambios"]


def puerta(res: dict) -> list[str]:
    """Suelo de regresión (solo BM25, determinista): ninguna métrica puede caer más de 2 puntos por debajo de eval/baselines/capacidades-suelo.json."""
    if not SUELO.exists():
        return [f"no hay suelo ({SUELO}): créalo con --guardar-suelo"]
    s = json.loads(SUELO.read_text(encoding="utf-8"))
    if s.get("huella") != res["banco"]["huella"]:
        return [f"el banco cambió ({s.get('huella')} → {res['banco']['huella']}): regenera el suelo con --guardar-suelo y revisa el cambio"]
    m = res["configuraciones"]["bm25"]
    fallos = []
    for rg in ("produccion", "todas"):
        t = m[rg]["test"]
        for k, v in (("top1", t["top1"]["puntuacion"]), ("precision_ninguna", t["precision_ninguna"]["puntuacion"])):
            if v is not None and v < s[rg][k] - 0.02:
                fallos.append(f"{rg}/{k}: {v:.1%} < suelo {s[rg][k]:.1%}")
        if t["ruta_equivocada"]["puntuacion"] > s[rg]["ruta_equivocada"] + 0.02:
            fallos.append(f"{rg}/ruta_equivocada: {t['ruta_equivocada']['puntuacion']:.1%} > suelo {s[rg]['ruta_equivocada']:.1%}")
    return fallos


def guardar_suelo(res: dict) -> None:
    m = res["configuraciones"]["bm25"]
    SUELO.parent.mkdir(parents=True, exist_ok=True)
    SUELO.write_text(json.dumps({"huella": res["banco"]["huella"], "fecha": time.strftime("%Y-%m-%d"), "nota": "BM25 solo, partición test; sube con mejoras, nunca baja sin decisión",
                                 **{rg: {"top1": m[rg]["test"]["top1"]["puntuacion"], "precision_ninguna": m[rg]["test"]["precision_ninguna"]["puntuacion"],
                                         "ruta_equivocada": m[rg]["test"]["ruta_equivocada"]["puntuacion"]} for rg in ("produccion", "todas")}},
                                ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ollama", default="http://127.0.0.1:11434")
    ap.add_argument("--sin-ollama", action="store_true")
    ap.add_argument("--embeddings", default="", help="solo estos modelos de embeddings (nombres base, coma)")
    ap.add_argument("--comparar", default="", help="JSON anterior (por defecto, el último capacidades-ruta-*.json)")
    ap.add_argument("--salida", default="")
    ap.add_argument("--puerta", action="store_true")
    ap.add_argument("--guardar-suelo", action="store_true")
    ap.add_argument("--calibrar", action="store_true", help="calibra los umbrales de cada embedder con la partición de calibración y mide en test (filas «+cal»)")
    ap.add_argument("--aplicar-umbrales", default="", metavar="DIR_DATOS|auto",
                    help="con --calibrar: escribe <DIR_DATOS>/capabilities/thresholds.json («auto» = la carpeta de datos de la app en este equipo) (el enrutador lo lee al decidir); sin esto solo se guarda en eval/results")
    a = ap.parse_args(argv)
    from eval.andromeda_suites import capacidades as C
    sal = Path(a.salida) if a.salida else RESULTADOS / f"capacidades-ruta-{time.strftime('%Y%m%d-%H%M%S')}.json"
    previos = sorted(p for p in glob.glob(str(RESULTADOS / "capacidades-ruta-*.json")) if Path(p) != sal)
    previo_p = Path(a.comparar) if a.comparar else (Path(previos[-1]) if previos else None)
    res = asyncio.run(C.medir_ruta(None if a.sin_ollama else a.ollama, filtro_embeddings=[x for x in a.embeddings.split(",") if x] or None,
                                 calibrar=a.calibrar))
    res["generado"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    deltas = comparar(res, json.loads(previo_p.read_text(encoding="utf-8"))) if previo_p and previo_p.exists() else []
    sal.parent.mkdir(parents=True, exist_ok=True)
    from app.core.fsutil import atomic_write_text
    atomic_write_text(sal, json.dumps(res, ensure_ascii=False, indent=1))
    atomic_write_text(sal.with_suffix(".md"), md(res, deltas))
    print(md(res, deltas))
    print(f"→ {sal}  ·  {sal.with_suffix('.md')}")
    if a.calibrar:
        uj = umbrales_json(res)
        up = sal.with_name(sal.stem.replace("capacidades-ruta", "capacidades-umbrales") + ".json")
        atomic_write_text(up, json.dumps(uj, ensure_ascii=False, indent=1))
        print(f"umbrales calibrados → {up}")
        if a.aplicar_umbrales and uj["by_embedder"]:
            if a.aplicar_umbrales == "auto":
                from app.core.paths import data_dir
                destino = data_dir()
            else:
                destino = Path(a.aplicar_umbrales).expanduser()
            dst = destino / "capabilities" / "thresholds.json"
            dst.parent.mkdir(parents=True, exist_ok=True)
            previo = {}
            try:
                previo = json.loads(dst.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
            previo.setdefault("by_embedder", {}).update(uj["by_embedder"])
            atomic_write_text(dst, json.dumps(previo, ensure_ascii=False, indent=1))
            print(f"aplicados en {dst}")
    if a.guardar_suelo:
        guardar_suelo(res)
        print(f"suelo guardado en {SUELO}")
    if a.puerta:
        f = puerta(res)
        print("PUERTA:", "ok" if not f else "\n  " + "\n  ".join(f))
        return 1 if f else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
