#!/usr/bin/env python3
"""Informe TOTALMENTE DESCRIPTIVO de una ejecución del banco multimodelo (lote TELEMETRÍA): `.md` legible + `.json` agregado.

Entrada: el JSON de `eval.harness_multi` (con o sin --monitor; lo que no se midió sale como «no medido» con su motivo).
Salida: junto a la entrada, `telemetria-<sufijo>.md` y `telemetria-<sufijo>.json`.

  python -m eval.informe_telemetria eval/results/harness-multi-<fecha>.json

Cómo se calcula cada cifra (también va al final del .md):
  · éxito = unidades con éxito / unidades; latencias p50/p95/p99 = percentiles (interpolación lineal) de `segundos` por unidad;
  · tokens/s = tokens totales de la fase / segundos totales de la fase (ponderado; Ollama: eval_count/eval_duration y
    prompt_eval_count/prompt_eval_duration); carga = load_duration; TTFT = primer trozo (streaming) o carga + lectura (aproximado);
  · energía por tarea = media de `recursos.energia_j` por unidad; por 1k tokens GENERADOS (LOTE-R5-EVAL) = Σ energía de generación
    (potencia del SoC —o del sistema— × eval_duration ÷ peticiones a la vez) / tokens generados × 1000 (`metricas_energia`);
  · CPU/GPU media = media de las medias por unidad; picos = máximo de los picos.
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

from eval.monitor import TERMICO_ORDEN, percentil  # noqa: E402

MIN_N = 10            # mismo umbral que la propuesta del banco (UMBRALES["min_n"])
SUITES = ("code", "tools", "har05")


def _etq_temp(t) -> str:
    return "perfil" if t is None else f"{float(t):g}"


def _cfg(u: dict) -> str:
    return f"{u['tool_mode']}@T={_etq_temp(u.get('temperatura'))}"


def _media(xs):
    xs = [x for x in xs if x is not None]
    return round(statistics.fmean(xs), 3) if xs else None


def _max(xs):
    xs = [x for x in xs if x is not None]
    return round(max(xs), 3) if xs else None


def _ejemplo(u: dict) -> str:
    det = (u.get("muestras_otro") or [None])[0] or (u.get("error") or "") or "; ".join(u.get("fallos") or []) or f"parada: {u.get('parada')}"
    return f"{u['suite']}:{u['tarea']} #{u['rep']} — {str(det)[:160]}"


def bloque(us: list[dict]) -> dict:
    """Todas las métricas de un grupo de unidades."""
    n = len(us)
    errores: dict = {}
    ejemplos: dict = {}
    for u in us:
        for k, v in (u.get("errores") or {}).items():
            if v:
                errores[k] = errores.get(k, 0) + v
                if len(ejemplos.setdefault(k, [])) < 3:
                    ejemplos[k].append(_ejemplo(u))
    seg = [u.get("segundos") for u in us]
    inf = [u.get("inferencia") or {} for u in us]
    ln = sum(i.get("lectura_tokens") or 0 for i in inf)
    ls = sum(i.get("lectura_s") or 0 for i in inf)
    gn = sum(i.get("generacion_tokens") or 0 for i in inf)
    gs = sum(i.get("generacion_s") or 0 for i in inf)
    ttft = [x for i in inf for x in (i.get("ttft_s") or [])]
    rec = [u.get("recursos") or {} for u in us]
    ener = [r.get("energia_j") for r in rec if r.get("energia_j") is not None]
    toks = sum((u.get("tokens_entrada") or 0) + (u.get("tokens_salida") or 0) for u in us if (u.get("recursos") or {}).get("energia_j") is not None)
    from eval.harness_multi import metricas_energia
    e_gen = [(metricas_energia(r, i, 1).get("energia_j_generacion"), i.get("generacion_tokens")) for r, i in zip(rec, inf, strict=True) if r]
    e_gen = [(e, t) for e, t in e_gen if e is not None and t]
    termicos = [r.get("termico_peor") for r in rec if r.get("termico_peor")]
    fuentes_e = sorted({r.get("energia_fuente") for r in rec if r.get("energia_fuente")})
    return {
        "n": n, "exito": round(sum(bool(u.get("exito")) for u in us) / n, 3) if n else None,
        "errores": errores, "ejemplos": ejemplos,
        "rondas_mediana": statistics.median(u.get("rondas") or 0 for u in us) if n else None,
        "llamadas_herramienta": sum(u.get("llamadas") or 0 for u in us),
        "latencia_p50_s": percentil(seg, 0.5), "latencia_p95_s": percentil(seg, 0.95), "latencia_p99_s": percentil(seg, 0.99),
        "tokens_entrada": sum(u.get("tokens_entrada") or 0 for u in us), "tokens_salida": sum(u.get("tokens_salida") or 0 for u in us),
        "tokens_fuente": "+".join(sorted({u.get("tokens_fuente") or "ninguno" for u in us})),
        "llamadas_modelo": sum(i.get("llamadas_modelo") or 0 for i in inf),
        "lectura_tok_s": round(ln / ls, 2) if ln and ls else None, "generacion_tok_s": round(gn / gs, 2) if gn and gs else None,
        "generacion_tok_s_p50_llamada": percentil([x for i in inf for x in (i.get("por_llamada_tok_s") or [])], 0.5),
        "carga_s_total": round(sum(i.get("carga_s_total") or 0 for i in inf), 3) if any(i.get("carga_s_total") is not None for i in inf) else None,
        "carga_s_max": _max([i.get("carga_s_max") for i in inf]), "recargas": sum(i.get("recargas") or 0 for i in inf),
        "ttft_p50_s": percentil(ttft, 0.5), "ttft_p95_s": percentil(ttft, 0.95),
        "ttft_fuente": (None if not ttft else ("aproximado (carga + lectura; sin streaming)" if any(i.get("ttft_aprox") for i in inf if i.get("ttft_s"))
                                             else "medido (primer trozo/evento)")),
        "tiempos_fuente": "proveedor (Ollama *_duration)" if any(i.get("llamadas_con_tiempos") for i in inf) else "no medido (el proveedor no dio *_duration)",
        "energia_j_media_tarea": _media(ener), "energia_j_total": round(sum(ener), 3) if ener else None,
        "energia_wh_total": round(sum(ener) / 3600, 6) if ener else None,
        "energia_j_por_1k_tokens": round(sum(ener) / toks * 1000, 3) if ener and toks else None,
        "energia_j_por_1k_tok_gen": round(sum(e for e, _ in e_gen) / sum(t for _, t in e_gen) * 1000, 1) if e_gen else None,
        "energia_fuente": " | ".join(fuentes_e) if fuentes_e else "no medido (sin --monitor)",
        "potencia_media_w": _media([r.get("potencia_media_w") for r in rec]), "potencia_pico_w": _max([r.get("potencia_pico_w") for r in rec]),
        "cpu_media_pct": _media([r.get("cpu_total_media_pct") for r in rec]), "cpu_pico_pct": _max([r.get("cpu_total_pico_pct") for r in rec]),
        "cpu_ollama_media_pct": _media([r.get("cpu_ollama_media_pct") for r in rec]),
        "ram_pico_mb": _max([r.get("ram_pico_mb") for r in rec]), "rss_ollama_pico_mb": _max([r.get("rss_ollama_pico_mb") for r in rec]),
        "rss_andromeda_pico_mb": _max([r.get("rss_andromeda_pico_mb") for r in rec] + [u.get("rss_backend_pico_mb") for u in us]),
        "gpu_media_pct": _media([r.get("gpu_uso_media_pct") for r in rec]), "gpu_pico_pct": _max([r.get("gpu_uso_pico_pct") for r in rec]),
        "gpu_fuente": next((r.get("gpu_fuente") for r in rec if r.get("gpu_fuente")), "no medido (sin --monitor)"),
        "swap_crecio_mb_max": _max([r.get("swap_crecio_mb") for r in rec]),
        "presion_memoria_peor": max((r.get("presion_memoria_peor") for r in rec if r.get("presion_memoria_peor")),
                                    key=lambda p: {"normal": 0, "aviso": 1, "critica": 2}.get(p, 0), default=None),
        "termico_peor": max(termicos, key=lambda p: TERMICO_ORDEN.get(str(p).lower(), 1 if "limitado" in str(p) else 0)) if termicos else None,
        "cpu_limite_velocidad_min_pct": min((r["cpu_limite_velocidad_min_pct"] for r in rec if r.get("cpu_limite_velocidad_min_pct") is not None), default=None),
    }


def herramientas(us: list[dict]) -> dict:
    out: dict = {}
    for u in us:
        for nombre, d in (u.get("herramientas") or {}).items():
            a = out.setdefault(nombre, {"n": 0, "ok": 0, "ms": [], "fallos": {}})
            a["n"] += d.get("n", 0)
            a["ok"] += d.get("ok", 0)
            a["ms"] += d.get("ms") or []
            for k, v in (d.get("fallos") or {}).items():
                a["fallos"][k] = a["fallos"].get(k, 0) + v
    return {k: {"n": a["n"], "exito": round(a["ok"] / a["n"], 3) if a["n"] else None, "p50_ms": percentil(a["ms"], 0.5),
                "p95_ms": percentil(a["ms"], 0.95), "max_ms": _max(a["ms"]), "fallos": a["fallos"]}
            for k, a in sorted(out.items(), key=lambda kv: -kv[1]["n"])}


def agregar(res: dict) -> dict:
    from eval.harness_multi import no_aplica           # HARNESS-EVIDENCIA: modo rechazado por el runtime ≠ 0 % del modelo
    todas = res.get("unidades") or []
    us = [u for u in todas if not no_aplica(u)]
    no_ap: dict = {}
    for u in todas:
        if no_aplica(u):
            d = no_ap.setdefault(u["modelo"], {})
            d[u["tool_mode"]] = d.get(u["tool_mode"], 0) + 1
    for m, v in (res.get("modelos") or {}).items():
        for md in (v.get("no_aplicable") or {}):
            no_ap.setdefault(m, {}).setdefault(md, 0)
    tel = res.get("telemetria") or {}
    comp = res.get("comparabilidad") or {}
    grupos, globales = [], []
    for m in sorted({u["modelo"] for u in us}):
        for cfg in sorted({_cfg(u) for u in us if u["modelo"] == m}):
            g_us = [u for u in us if u["modelo"] == m and _cfg(u) == cfg]
            globales.append({"modelo": m, "config": cfg, **bloque(g_us)})
            for s in [x for x in SUITES if any(u["suite"] == x for u in g_us)]:
                grupos.append({"modelo": m, "config": cfg, "suite": s, **bloque([u for u in g_us if u["suite"] == s])})
    por_modelo_herr = {m: herramientas([u for u in us if u["modelo"] == m]) for m in sorted({u["modelo"] for u in us})}
    out = {"version": 1, "generado": time.strftime("%Y-%m-%dT%H:%M:%S"), "fuente": res.get("_ruta"), "proveedor": res.get("proveedor"),
           "completo": res.get("completo"), "fechas": [res.get("fecha_inicio"), res.get("fecha_actualizacion")],
           "equipo": {**(comp.get("hardware") or {}), **(tel.get("equipo") or {})}, "ollama_version": comp.get("ollama_version"),
           "commit": comp.get("commit"), "fuentes": tel.get("monitor") or {"nota": "sin --monitor: no hay CPU/RAM/GPU/energía por unidad"},
           "modelos": res.get("modelos") or {}, "globales": globales, "grupos": grupos,
           "herramientas": herramientas(us), "herramientas_por_modelo": por_modelo_herr}
    out["ranking"], out["recomendaciones"] = ranking(out)
    out["avisos"] = avisos(out, us)
    out["no_aplicable"] = no_ap
    for m, d in sorted(no_ap.items()):
        out["avisos"].insert(0, f"NO APLICABLE {m}: modo(s) {', '.join(sorted(d))} rechazados por el runtime (sin capacidad «tools»); "
                                f"{sum(d.values())} unidades excluidas del éxito (no son un 0 % del modelo)")
    return out


def _orden(b: dict):
    return (-(b.get("exito") or 0), -(b.get("generacion_tok_s") or 0), b.get("energia_j_media_tarea") or 1e18)


def ranking(agg: dict) -> tuple[dict, list[str]]:
    """Por suite: la MEJOR configuración de cada modelo, ordenadas por éxito, luego tokens/s de generación, luego energía."""
    rk: dict = {}
    rec: list[str] = []
    for s in SUITES:
        gs = [g for g in agg["grupos"] if g["suite"] == s]
        mejores = {}
        for g in sorted(gs, key=_orden):
            mejores.setdefault(g["modelo"], g)
        filas = sorted(mejores.values(), key=_orden)
        rk[s] = [{"modelo": g["modelo"], "config": g["config"], "n": g["n"], "exito": g["exito"], "generacion_tok_s": g["generacion_tok_s"],
                  "latencia_p50_s": g["latencia_p50_s"], "energia_j_media_tarea": g["energia_j_media_tarea"]} for g in filas]
        if filas:
            a = filas[0]
            pocas = " (muestra pequeña: n<%d, orientativo)" % MIN_N if a["n"] < MIN_N else ""
            txt = f"{s}: mejor {a['modelo']} en {a['config']} — éxito {a['exito']:.0%} (n={a['n']})"
            if len(filas) > 1:
                b = filas[1]
                txt += f"; segundo {b['modelo']} ({b['exito']:.0%})"
            rec.append(txt + pocas)
    for m in sorted({g["modelo"] for g in agg["globales"]}):
        cfgs = sorted([g for g in agg["globales"] if g["modelo"] == m and not g["config"].startswith("auto")], key=_orden)   # HAR-05 (auto) no compite
        if len(cfgs) >= 2 and cfgs[0]["config"].split("@")[0] != cfgs[1]["config"].split("@")[0]:
            a, b = cfgs[0], cfgs[1]
            dif = (a["exito"] or 0) - (b["exito"] or 0)
            fuerza = "evidencia suficiente" if min(a["n"], b["n"]) >= MIN_N and dif >= 0.15 else "diferencia pequeña o muestra corta"
            rec.append(f"{m}: mejor modo {a['config']} ({a['exito']:.0%}) frente a {b['config']} ({b['exito']:.0%}) — {fuerza}")
    rapidos = sorted([g for g in agg["globales"] if g.get("generacion_tok_s")], key=lambda g: -g["generacion_tok_s"])
    if rapidos:
        rec.append(f"más rápido generando: {rapidos[0]['modelo']} ({rapidos[0]['generacion_tok_s']} tok/s)")
    eficientes = sorted([g for g in agg["globales"] if g.get("energia_j_por_1k_tok_gen")], key=lambda g: g["energia_j_por_1k_tok_gen"])
    if eficientes:
        rec.append(f"más eficiente: {eficientes[0]['modelo']} ({eficientes[0]['energia_j_por_1k_tok_gen']} J por 1k tokens generados)")
    return rk, rec


def avisos(agg: dict, us: list[dict]) -> list[str]:
    out = []
    for g in agg["globales"]:
        q = f"{g['modelo']} · {g['config']}"
        if g.get("termico_peor") and (TERMICO_ORDEN.get(str(g["termico_peor"]).lower(), 0) >= 1 or "limitado" in str(g["termico_peor"])):
            out.append(f"THROTTLING {q}: estado térmico «{g['termico_peor']}» (límite CPU {g.get('cpu_limite_velocidad_min_pct')} %): las latencias pueden estar infladas")
        if (g.get("swap_crecio_mb_max") or 0) > 100 or g.get("presion_memoria_peor") in ("aviso", "critica"):
            out.append(f"MEMORIA {q}: swap +{g.get('swap_crecio_mb_max')} MB, presión {g.get('presion_memoria_peor')}: el modelo no cabe holgado (baja contexto o cuantización)")
        if g.get("recargas") and g.get("llamadas_modelo") and g["recargas"] > max(1, g["llamadas_modelo"] * 0.1):
            out.append(f"RECARGAS {q}: {g['recargas']} de {g['llamadas_modelo']} llamadas cargaron el modelo (≥1 s): revisa keep_alive / un solo LLM")
        if g.get("errores", {}).get("error_proveedor"):
            out.append(f"PROVEEDOR {q}: {g['errores']['error_proveedor']} errores del proveedor (timeout/HTTP); ejemplos en la tabla de errores")
        if g["n"] < MIN_N:
            out.append(f"MUESTRA {q}: n={g['n']} < {MIN_N}: las tasas son orientativas")
        if "estimado" in (g.get("tokens_fuente") or ""):
            out.append(f"TOKENS {q}: parte de los tokens son ESTIMADOS (el proveedor no los dio)")
    for m, d in agg["modelos"].items():
        f = d.get("ficha") or {}
        if f.get("en_gpu_pct") is not None and f["en_gpu_pct"] < 100:
            out.append(f"GPU {m}: solo {f['en_gpu_pct']} % del modelo en GPU (Metal); el resto va a CPU y será lento")
    if not any((u.get("recursos") or {}).get("energia_j") is not None for u in us):
        out.append("ENERGÍA: no medida (sin --monitor, o sin batería/powermetrics). En el Mac: banco-modelos.command y responde «s» a powermetrics")
    if any((u.get("inferencia") or {}).get("ttft_aprox") for u in us):
        out.append("TTFT: aproximado (carga + lectura del prompt) en las unidades sin streaming; en HAR-05 es el primer evento real")
    return out


def _f(v, suf=""):
    if v is None:
        return "—"
    if isinstance(v, float):
        return f"{v:.3g}{suf}" if abs(v) < 1000 else f"{v:.0f}{suf}"
    return f"{v}{suf}"


def a_markdown(a: dict) -> str:
    e = a["equipo"]
    L = [f"# Telemetría del banco multimodelo · {a.get('proveedor')}", "",
         f"Generado {a['generado']} · ejecución {a['fechas'][0]} → {a['fechas'][1]} · {'completa' if a.get('completo') else 'INCOMPLETA (reanudable)'} · commit `{a.get('commit')}`", ""]
    if a.get("proveedor") != "ollama":
        L += ["> Proveedor SIMULADO: valida el arnés, no mide modelos.", ""]
    partes = [e.get("chip") or e.get("cpu") or "—", e.get("modelo"),
              f"{e['nucleos_p']}P+{e.get('nucleos_e') or 0}E núcleos" if e.get("nucleos_p") else f"{e.get('cpu_count') or e.get('nucleos_logicos') or '?'} núcleos lógicos",
              f"GPU {e['gpu_nucleos']} núcleos" if e.get("gpu_nucleos") else None, f"RAM {e.get('ram_gb')} GB"]
    L += ["## 1. Equipo, sistema y fuentes de medida", "",
          "- Equipo: " + " · ".join(str(x) for x in partes if x),
          f"- Sistema: {e.get('so') or e.get('os')} {e.get('version_so') or ''} ({e.get('arquitectura') or e.get('machine')}) · Python {e.get('python') or '—'} · "
          f"Ollama {a.get('ollama_version') or '—'} · hw_id `{e.get('hw_id')}`", "",
          "| métrica | fuente en esta ejecución |", "|---|---|"]
    fu = a["fuentes"]
    for k, et in (("procesos", "CPU/RSS por proceso"), ("potencia_sistema", "potencia del sistema (batería)"), ("powermetrics", "potencia CPU/GPU/ANE"),
                  ("gpu", "uso de GPU")):
        L.append(f"| {et} | {fu.get(k) or '—'} |")
    if "procesos_inferencia_vistos" in fu:
        L.append(f"| procesos de inferencia vistos | {', '.join(fu.get('procesos_inferencia_vistos') or []) or 'ninguno (¿runner con otro nombre?)'} |")
    ad = fu.get("adaptador") or {}
    L.append(f"| cargador | {ad.get('vatios') or '—'} W ({ad.get('fuente') or '—'}) |")
    con_t = any(g.get("llamadas_modelo") for g in a["globales"])
    L.append("| tokens y tiempos de inferencia | " + ("proveedor (Ollama: eval_count/eval_duration, prompt_eval_*, load_duration)" if con_t else
             "NO presentes: resultado anterior al lote de telemetría (solo había recuentos de tokens); vuelve a medir") + " |")
    L += ["", "## 2. Modelos", "", "| modelo | estado | familia | parámetros | cuantización | tamaño GB | contexto máx | cargado GB | en GPU % | activación s | activación J |",
          "|---|---|---|---|---|---|---|---|---|---|---|"]
    for m, d in a["modelos"].items():
        f, ra = d.get("ficha") or {}, d.get("recursos_activacion") or {}
        L.append(f"| {m} | {d.get('estado')} | {_f(f.get('familia'))} | {_f(f.get('parametros'))} | {_f(f.get('cuantizacion'))} | {_f(f.get('tamano_gb'))} | "
                 f"{_f(f.get('contexto_max'))} | {_f(f.get('cargado_gb'))} | {_f(f.get('en_gpu_pct'))} | {_f(ra.get('segundos'))} | {_f(ra.get('energia_j'))} |")
    L += ["", "## 3. Resultados por modelo × modo × suite", "",
          "| modelo | config | suite | n | éxito | rondas | lat p50/p95/p99 s | llamadas modelo | lectura tok/s | gen tok/s | carga s (tot/máx) | recargas | TTFT p50/p95 s | tokens ent/sal |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    filas = sorted(a["globales"] + a["grupos"], key=lambda g: (g["modelo"], g["config"], g.get("suite", "")))
    for g in filas:
        L.append(f"| {g['modelo']} | {g['config']} | {g.get('suite', '**global**')} | {g['n']} | {_f(g['exito'])} | {_f(g['rondas_mediana'])} | "
                 f"{_f(g['latencia_p50_s'])}/{_f(g['latencia_p95_s'])}/{_f(g['latencia_p99_s'])} | {g['llamadas_modelo']} | {_f(g['lectura_tok_s'])} | "
                 f"{_f(g['generacion_tok_s'])} | {_f(g['carga_s_total'])}/{_f(g['carga_s_max'])} | {g['recargas']} | {_f(g['ttft_p50_s'])}/{_f(g['ttft_p95_s'])} | "
                 f"{g['tokens_entrada']}/{g['tokens_salida']} ({g['tokens_fuente']}) |")
    L += ["", "### Recursos y energía", "",
          "| modelo | config | suite | energía J/tarea | J por 1k tok generados | Wh total | potencia media/pico W | CPU media/pico % | CPU ollama % | RAM pico MB | RSS ollama MB | GPU media/pico % | swap +MB | presión | térmico |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for g in filas:
        L.append(f"| {g['modelo']} | {g['config']} | {g.get('suite', '**global**')} | {_f(g['energia_j_media_tarea'])} | {_f(g.get('energia_j_por_1k_tok_gen'))} | "
                 f"{_f(g['energia_wh_total'])} | {_f(g['potencia_media_w'])}/{_f(g['potencia_pico_w'])} | {_f(g['cpu_media_pct'])}/{_f(g['cpu_pico_pct'])} | "
                 f"{_f(g['cpu_ollama_media_pct'])} | {_f(g['ram_pico_mb'])} | {_f(g['rss_ollama_pico_mb'])} | {_f(g['gpu_media_pct'])}/{_f(g['gpu_pico_pct'])} | "
                 f"{_f(g['swap_crecio_mb_max'])} | {_f(g['presion_memoria_peor'])} | {_f(g['termico_peor'])} |")
    fuentes_e = sorted({g["energia_fuente"] for g in a["globales"]})
    L += ["", "Fuente de la energía: " + (" · ".join(fuentes_e) or "—"), "", "### Errores por clase (con ejemplos)", ""]
    hay = False
    for g in a["globales"]:
        if g["errores"]:
            hay = True
            L.append(f"- **{g['modelo']} · {g['config']}**: " + ", ".join(f"{k} {v}" for k, v in sorted(g["errores"].items(), key=lambda kv: -kv[1])))
            for k, ej in g["ejemplos"].items():
                for x in ej:
                    L.append(f"  - `{k}` {x}")
    if not hay:
        L.append("- ninguno")
    L += ["", "## 4. Herramientas (todas las unidades con bucle real: code y har05)", "",
          "| herramienta | llamadas | éxito | p50 ms | p95 ms | máx ms | fallos por clase |", "|---|---|---|---|---|---|---|"]
    for k, d in a["herramientas"].items():
        L.append(f"| {k} | {d['n']} | {_f(d['exito'])} | {_f(d['p50_ms'])} | {_f(d['p95_ms'])} | {_f(d['max_ms'])} | "
                 f"{', '.join(f'{c} {v}' for c, v in d['fallos'].items()) or '—'} |")
    if not a["herramientas"]:
        L.append("| — | 0 | — | — | — | — | (la suite tools solo puntúa la llamada; no ejecuta herramientas) |")
    L += ["", "## 5. Ranking por suite (mejor configuración de cada modelo)", ""]
    for s, filas_r in a["ranking"].items():
        if filas_r:
            L.append(f"**{s}**: " + " > ".join(f"{r['modelo']} ({_f(r['exito'])}, {_f(r['generacion_tok_s'])} tok/s, {r['config']})" for r in filas_r))
    L += ["", "## 6. Recomendaciones basadas en evidencia", ""] + [f"- {r}" for r in a["recomendaciones"] or ["sin datos suficientes"]]
    L += ["", "## 7. Avisos", ""] + [f"- {x}" for x in a["avisos"] or ["ninguno"]]
    L += ["", "## 8. Cómo se calcula cada cifra", "",
          "- **éxito**: unidades con estado final correcto / unidades. **p50/p95/p99**: percentiles con interpolación lineal de la duración de cada unidad.",
          "- **tokens/s**: suma de tokens / suma de segundos de esa fase según Ollama (generación: eval_count/eval_duration; lectura: prompt_eval_count/prompt_eval_duration). "
          "Es una media ponderada; «gen tok/s p50 llamada» está en el JSON.",
          "- **carga**: load_duration (≥1 s cuenta como recarga del modelo). **TTFT**: primer trozo con streaming; sin streaming = carga + lectura (aproximado).",
          "- **energía**: potencia media del tramo × duración. Sistema completo = batería V·I (en batería) o SystemLoad de ioreg; SoC = powermetrics CPU+GPU+ANE. "
          "Con una sola muestra en el tramo se extrapola y se marca «estimado». HAR-05 corre por lotes: su energía se reparte por tiempo.",
          "- **CPU %**: del equipo entero (100 % = todos los núcleos). **RSS**: memoria residente sumada del grupo de procesos.",
          "", f"Datos completos: `{Path(str(a.get('fuente') or 'resultado')).name}` y el `.json` de este informe."]
    try:                                              # BENCH-ESCALA: resumen del último marcador (si existe), sin tocar lo anterior
        from eval.scorecard import seccion_telemetria
        L += seccion_telemetria(Path(str(a.get("fuente") or RAIZ / "eval" / "results" / "x")).parent)
    except Exception:                                 # noqa: BLE001 — el informe de telemetría nunca falla por el marcador
        pass
    return "\n".join(L) + "\n"


def escribir(entrada: Path, destino: Path | None = None) -> tuple[Path, Path]:
    res = json.loads(Path(entrada).read_text(encoding="utf-8"))
    res["_ruta"] = str(entrada)
    agg = agregar(res)
    sufijo = Path(entrada).stem.replace("harness-multi-", "")
    destino = destino or Path(entrada).parent
    md, js = destino / f"telemetria-{sufijo}.md", destino / f"telemetria-{sufijo}.json"
    try:
        from app.core.fsutil import atomic_write_text
    except Exception:                                 # noqa: BLE001
        def atomic_write_text(p, t):
            Path(p).write_text(t, encoding="utf-8")
    destino.mkdir(parents=True, exist_ok=True)
    atomic_write_text(js, json.dumps(agg, ensure_ascii=False, indent=1))
    atomic_write_text(md, a_markdown(agg))
    return md, js


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        print(__doc__)
        return 2
    md, js = escribir(Path(argv[0]))
    print(f"{md}\n{js}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
