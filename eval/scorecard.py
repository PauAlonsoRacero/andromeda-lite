#!/usr/bin/env python3
"""eval/scorecard.py — MARCADOR unificado por modelo (lote BENCH-ESCALA): «Escala pública» + «Andromeda» + rendimiento + índice.

  python -m eval.scorecard                                   # último eval/results/escala-*.json
  python -m eval.scorecard eval/results/escala-20261125.json [otro.json …]   # varios: se combinan (el más reciente manda)

Salida: eval/results/scorecard-<fecha>.md y .json.

· Escala pública: cada benchmark estándar con su puntuación, IC 95 %, n, método y versión del dataset. La columna «referencia»
  sale SOLO de `eval/std/referencias.json` (cifras publicadas que Pau escribe con fuente y fecha); nunca se inventa.
· Andromeda: harness (code/tools/HAR-05), inyección, skills, plugins/MCP, memoria/RAG, artefactos, seguridad.
· Rendimiento (de los tiempos que da Ollama en cada respuesta): generación y lectura en tok/s (ponderado), TTFT mediano
  (aproximado sin streaming) y, si se ejecutó con --monitor, energía por 1k tokens.
· Índice compuesto: media ponderada por GRUPOS (`eval/std/pesos_indice.json`, editable) de las puntuaciones 0–1 disponibles; si
  falta un grupo su peso se reparte entre los medidos y se informa la COBERTURA (peso medido / peso total). Dos índices solo son
  comparables con la misma cobertura y el mismo perfil.
"""
from __future__ import annotations

import json
import statistics
import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
for _p in (RAIZ, RAIZ / "backend"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

RESULTADOS = RAIZ / "eval" / "results"
REFERENCIAS = RAIZ / "eval" / "std" / "referencias.json"
PESOS = RAIZ / "eval" / "std" / "pesos_indice.json"
NO_IDENTICO = [
    "Cuantización: los modelos locales corren cuantizados (GGUF); las cifras publicadas suelen ser de pesos completos.",
    "Plantilla y harness: réplica documentada del método oficial; los laboratorios usan su harness interno (prompts, nº de "
    "ejemplos, razonamiento, muestreo y nº de pasadas pueden diferir).",
    "Muestra: en «rápido»/«estándar» se usa una muestra fija; el IC 95 % cubre ese muestreo, no la variación entre ejecuciones.",
    "Contaminación y fechas: los benchmarks antiguos pueden estar en el entrenamiento; LiveCodeBench filtra por fecha de corte.",
]


def _leer(p: Path) -> dict:
    return json.loads(Path(p).read_text(encoding="utf-8"))


def referencias(ruta: Path = REFERENCIAS) -> dict:
    """{bench: [entradas con valor]} — solo las que Pau rellenó (valor numérico + fuente)."""
    try:
        d = _leer(ruta).get("referencias", {})
    except (OSError, ValueError):
        return {}
    return {k: [e for e in v if isinstance(e, dict) and isinstance(e.get("valor"), (int, float)) and e.get("fuente")]
            for k, v in d.items() if any(isinstance(e, dict) and isinstance(e.get("valor"), (int, float)) and e.get("fuente") for e in v)}


def pesos(ruta: Path = PESOS) -> dict:
    return _leer(ruta)


def combinar(entradas: list[dict]) -> dict:
    """Varios escala-*.json → {modelo: {bench: resultado}} (el último de la lista manda) + perfiles vistos."""
    out, perfiles, hw = {}, set(), None
    for e in entradas:
        perfiles.add(e.get("perfil"))
        hw = e.get("hardware") or hw
        for m, blq in (e.get("modelos") or {}).items():
            d = out.setdefault(m, {"ficha": {}, "benchmarks": {}})
            d["ficha"].update(blq.get("ficha") or {})
            d["benchmarks"].update(blq.get("benchmarks") or {})
    return {"modelos": out, "perfiles": sorted(p for p in perfiles if p), "hardware": hw}


def rendimiento(bench: dict) -> dict:
    """tok/s, TTFT y energía. LOTE-R5-EVAL: dos métricas de energía definidas en `eval.harness_multi.metricas_energia`:
    J por 1k tokens GENERADOS (solo el tiempo de generación del modelo) y J por TAREA (ventana entera / ítems). Si las suites propias
    corrieron a la vez y el resultado es anterior al reparto (ventanas solapadas), se reparte aquí sobre una copia: nunca se suma la
    misma ventana varias veces."""
    import copy
    from eval.harness_multi import metricas_energia, repartir_energia_concurrente
    bench = {k: copy.deepcopy(v) for k, v in bench.items()}
    solapadas = [r for r in bench.values() if r.get("seccion") == "andromeda" and (r.get("recursos") or {}).get("energia_j") is not None
                 and float((r.get("recursos") or {}).get("segundos") or 0) > 1 and not (r.get("recursos") or {}).get("reparto")]
    if len(solapadas) >= 2:
        repartir_energia_concurrente(solapadas)
    ln = ls = gn = gs = 0.0
    ttft, ener, tareas, e_gen, toks_gen = [], 0.0, 0, 0.0, 0
    for r in bench.values():
        i = r.get("inferencia") or {}
        if i.get("lectura_tokens") and i.get("lectura_s"):
            ln, ls = ln + i["lectura_tokens"], ls + i["lectura_s"]
        if i.get("generacion_tokens") and i.get("generacion_s"):
            gn, gs = gn + i["generacion_tokens"], gs + i["generacion_s"]
        ttft += [x for x in i.get("ttft_s") or [] if x is not None]
        rec = r.get("recursos") or {}
        if rec.get("energia_j") is not None and r.get("n_items") and float(rec.get("segundos") or 0) > 1:
            ener += float(rec["energia_j"])
            tareas += int(r["n_items"])
        met = metricas_energia(rec, i, r.get("n_items") or 1) if rec else {}
        if met.get("energia_j_generacion") is not None:
            e_gen += met["energia_j_generacion"]
            toks_gen += int(i.get("generacion_tokens") or 0)
    return {"generacion_tok_s": round(gn / gs, 2) if gs else None, "lectura_tok_s": round(ln / ls, 2) if ls else None,
            "ttft_p50_s": round(statistics.median(ttft), 3) if ttft else None,
            "ttft_aprox": any((r.get("inferencia") or {}).get("ttft_aprox") for r in bench.values()),
            "energia_j_por_1k_tok_gen": round(e_gen / toks_gen * 1000, 1) if toks_gen else None,
            "energia_j_por_tarea": round(ener / tareas, 1) if tareas else None,
            "tokens": int(ln + gn) or None}


def indice(bench: dict, conf: dict) -> dict:
    grupos = conf["grupos"]
    dentro = conf.get("dentro") or {}
    total = sum(g["peso"] for g in grupos.values())
    por, medido = {}, 0.0
    for nombre, g in grupos.items():
        vals = [(bench[b]["puntuacion"], (dentro.get(nombre) or {}).get(b, 1.0)) for b in g["benchmarks"]
                if b in bench and bench[b].get("estado") == "ok" and isinstance(bench[b].get("puntuacion"), (int, float))]
        if vals:
            w = sum(p for _, p in vals)
            por[nombre] = round(sum(v * p for v, p in vals) / w, 4)
            medido += g["peso"]
    if not por:
        return {"valor": None, "cobertura": 0.0, "por_grupo": {}}
    valor = sum(por[n] * grupos[n]["peso"] for n in por) / medido
    return {"valor": round(valor, 4), "cobertura": round(medido / total, 3), "por_grupo": por, "pesos_version": conf.get("version")}


def construir(entradas: list[dict], fuentes: list[str] | None = None, *, refs: dict | None = None, conf: dict | None = None) -> dict:
    from eval.std import registry as R
    R.cargar_todo()
    comb = combinar(entradas)
    refs = referencias() if refs is None else refs
    conf = pesos() if conf is None else conf
    out = {"version": 1, "fecha": time.strftime("%Y-%m-%d %H:%M"), "fuentes": fuentes or [], "perfiles": comb["perfiles"],
           "hardware": comb["hardware"], "avisos_no_identico": NO_IDENTICO, "modelos": {}}
    for m, blq in comb["modelos"].items():
        bench = blq["benchmarks"]
        filas = {"publica": {}, "andromeda": {}}
        for bid, r in bench.items():
            sec = r.get("seccion") or (R.REGISTRO[bid].seccion if bid in R.REGISTRO else "publica")
            filas[sec][bid] = {"nombre": r.get("nombre"), "estado": r.get("estado"), "motivo": r.get("motivo"),
                               "puntuacion": r.get("puntuacion"), "ic95": r.get("ic95"), "n": r.get("n_items"), "metrica": r.get("metrica"),
                               "metodo": r.get("metodo"), "dataset": (r.get("dataset") or {}).get("commit") or (r.get("dataset") or {}).get("huella"),
                               "perfil": r.get("perfil"), "avisos": r.get("avisos") or [],
                               "referencia_publica": refs.get(bid) or None}
        out["modelos"][m] = {"ficha": blq.get("ficha") or {}, **filas, "rendimiento": rendimiento(bench), "indice": indice(bench, conf)}
    return out


def _pct(v) -> str:
    return "—" if v is None else f"{100 * v:.1f}"


def _ic(ic) -> str:
    return "" if not ic or ic[0] is None else f"[{_pct(ic[0])}–{_pct(ic[1])}]"


def _fila(bid: str, f: dict) -> str:
    if f["estado"] != "ok":
        return f"| {f.get('nombre') or bid} | {f['estado']}: {(f.get('motivo') or '')[:90]} | | | | |"
    refs = "; ".join(f"{e.get('modelo')}: {_pct(e['valor'])} ({e.get('fuente')}, {e.get('fecha')})" for e in f.get("referencia_publica") or [])
    return (f"| {f.get('nombre') or bid} | **{_pct(f['puntuacion'])}** {_ic(f['ic95'])} | {f.get('n')} | {f.get('metodo') or ''} | "
            f"{(f.get('dataset') or '')[:12]} | {refs or '—'} |")


def a_markdown(sc: dict) -> str:
    L = [f"# Marcador de modelos locales · {sc['fecha']}", "",
         f"Perfil(es): {', '.join(sc['perfiles']) or '—'} · fuentes: {', '.join(Path(x).name for x in sc['fuentes']) or '—'}", ""]
    if sc["modelos"]:
        L += ["## Resumen", "", "| modelo | índice | cobertura | gen tok/s | lectura tok/s | TTFT p50 s | J/1k tok generados | J/tarea |",
              "|---|---|---|---|---|---|---|---|"]
        for m, d in sc["modelos"].items():
            i, r = d["indice"], d["rendimiento"]
            L.append(f"| {m} | {_pct(i['valor'])} | {i['cobertura']:.0%} | {r['generacion_tok_s'] or '—'} | {r['lectura_tok_s'] or '—'} | "
                     f"{r['ttft_p50_s'] if r['ttft_p50_s'] is not None else '—'}{' (aprox.)' if r['ttft_aprox'] else ''} | "
                     f"{r.get('energia_j_por_1k_tok_gen') or '—'} | {r.get('energia_j_por_tarea') or '—'} |")
        L += ["", "J/1k tok generados: potencia del SoC (o del sistema sin powermetrics) × tiempo de generación de Ollama ÷ peticiones a la "
              "vez ÷ tokens generados × 1000. J/tarea: energía de la ventana entera (lectura, herramientas y esperas incluidas) ÷ ítems."]
        L.append("")
    for m, d in sc["modelos"].items():
        f = d["ficha"]
        L += [f"## {m}", "", f"Cuantización: {f.get('cuantizacion') or 'desconocida'} · parámetros: {f.get('parametros') or '?'} · "
              f"contexto: {f.get('contexto_cargado') or f.get('contexto_max') or '?'}", "",
              "### Escala pública", "", "| benchmark | puntuación % [IC 95 %] | n | método | dataset | referencia publicada |",
              "|---|---|---|---|---|---|"]
        L += [_fila(b, x) for b, x in sorted(d["publica"].items())] or ["| (nada medido) | | | | | |"]
        L += ["", "### Andromeda", "", "| suite | puntuación % [IC 95 %] | n | método | versión | — |", "|---|---|---|---|---|---|"]
        L += [_fila(b, x) for b, x in sorted(d["andromeda"].items())] or ["| (nada medido) | | | | | |"]
        if d["indice"]["por_grupo"]:
            L += ["", "Índice por grupo: " + ", ".join(f"{k} {_pct(v)}" for k, v in d["indice"]["por_grupo"].items())]
        L.append("")
    L += ["## Por qué no es idéntico a lo publicado", ""] + [f"- {x}" for x in sc["avisos_no_identico"]]
    L += ["- Avisos específicos de cada benchmark: en el .json (`avisos`).",
          "- «referencia publicada» sale solo de `eval/std/referencias.json` (con fuente y fecha); vacío = nadie la ha escrito.",
          "", "Índice: media ponderada por grupos de `eval/std/pesos_indice.json`; con cobertura < 100 % el peso que falta se "
          "reparte entre lo medido. Compara índices solo con la misma cobertura y perfil."]
    return "\n".join(L) + "\n"


def escribir(entradas_rutas: list[Path], destino: Path | None = None) -> tuple[Path, Path]:
    entradas = [_leer(p) for p in entradas_rutas]
    sc = construir(entradas, [str(p) for p in entradas_rutas])
    destino = destino or RESULTADOS
    suf = time.strftime("%Y%m%d")
    md, js = destino / f"scorecard-{suf}.md", destino / f"scorecard-{suf}.json"
    try:
        from app.core.fsutil import atomic_write_text
    except Exception:                                 # noqa: BLE001
        def atomic_write_text(p, t):
            Path(p).write_text(t, encoding="utf-8")
    destino.mkdir(parents=True, exist_ok=True)
    atomic_write_text(js, json.dumps(sc, ensure_ascii=False, indent=1))
    atomic_write_text(md, a_markdown(sc))
    return md, js


def seccion_telemetria(directorio: Path = RESULTADOS) -> list[str]:
    """Líneas para el informe de telemetría: resumen del último scorecard-*.json (si existe)."""
    cands = sorted(Path(directorio).glob("scorecard-*.json"))
    if not cands:
        return []
    try:
        sc = _leer(cands[-1])
    except (OSError, ValueError):
        return []
    L = ["", f"## Marcador de escala ({cands[-1].name})", "", "| modelo | índice | cobertura | públicos medidos | Andromeda medidas |", "|---|---|---|---|---|"]
    for m, d in sc.get("modelos", {}).items():
        ok = lambda s: sum(1 for x in d.get(s, {}).values() if x.get("estado") == "ok")  # noqa: E731
        L.append(f"| {m} | {_pct(d['indice'].get('valor'))} | {d['indice'].get('cobertura', 0):.0%} | {ok('publica')} | {ok('andromeda')} |")
    L.append(f"\nDetalle: `{cands[-1].with_suffix('.md').name}`.")
    return L


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    rutas = [Path(a) for a in argv if not a.startswith("-")]
    if not rutas:
        cands = sorted(RESULTADOS.glob("escala-*.json"))
        if not cands:
            print("No hay eval/results/escala-*.json: ejecuta primero python -m eval.std --models <m>")
            return 2
        rutas = [cands[-1]]
    md, js = escribir(rutas)
    print(f"{md}\n{js}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
