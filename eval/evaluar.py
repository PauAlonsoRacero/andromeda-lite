#!/usr/bin/env python3
"""eval/evaluar.py — UNA orden y UN informe para evaluar modelos locales (lote EVALUAR-MODOS, 25-nov; decisiones de Pau delegadas).

  python -m eval.evaluar --modo rapido   [--modelos a,b]        # uso diario: objetivo 15–20 min por modelo EN TOTAL
  python -m eval.evaluar --modo completo [--modelos a,b]        # nocturno: muestras grandes fijas y método oficial
  python -m eval.evaluar --modo rapido --estimar                # tabla de duración por modelo (Rápido y Completo) y sale
  python -m eval.evaluar --modo completo --partes harness,publica   # por partes (reanudable: relanzar la MISMA orden sigue)
  Avanzado: --modo integro (datasets ENTEROS: días) · --avanzado-perfil rapido|estandar|completo (perfiles internos de siempre)

Junta, por modelo y SEGUIDO (todas las suites de un modelo sin cambiar de modelo: Lite tiene un solo LLM):
  1. banco de Andromeda (`eval.harness_multi`: code, tools, HAR-05, inyección; perfil rápido o completo, con su caché por digest);
  2. escala pública (`eval.std`: IFEval, BFCL, GSM8K, MMLU-Pro, HumanEval+ … con su muestra FIJA, plantilla y puntuador oficial);
  3. suites propias (`eval/andromeda_suites`: skills, MCP, memoria, artefactos, seguridad + lo del paso 1 leído de su JSON);
  4. solo Completo y modelos con capacidad «thinking»: mismo subconjunto CON razonamiento → ganancia de puntos vs coste y recomendación
     por tipo de tarea (`--aplicar-think` la guarda en el perfil del modelo; la app la usa solo si nadie fijó el nivel);
  5. externos (τ²-bench con simulador de usuario FIJO, BFCL multi-turn; Terminal-Bench/SWE-bench solo con --incluir) al final.
Salida: eval/results/evaluacion-<modo>-<fecha>.{json,md} con el marcador (`eval/scorecard.py`), telemetría, clase del modelo
(actualizada en su ficha salvo --no-aplicar-clase), simulador τ² usado y recomendación de razonamiento.

DECISIONES (docs/DECISIONES-maestro-ver4.2.md, 25-nov): razonamiento APAGADO en Rápido (y en la pasada principal de Completo);
simulador τ² = mejor modelo «Adaptado a Andromeda» instalado distinto del medido (o `--usuario-tau2`); sin ninguno, τ² «no disponible»
(nunca el propio modelo). Todo lo de aquí está probado con Ollama FALSO: NO VERIFICADO en el Mac.
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import hashlib
import json
import os
import re
import statistics
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

RAIZ = Path(__file__).resolve().parents[1]
for _p in (RAIZ, RAIZ / "backend"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

RESULTADOS = RAIZ / "eval" / "results"
VERSION = 1
MODOS_VISIBLES = ("rapido", "completo")
ANDROMEDA_IDS = ("skills", "mcp", "memoria", "artefactos", "seguridad", "capacidades_ruta", "capacidades_agente",
                 "harness_code", "harness_tools", "harness_har05", "harness_inyeccion")
HARNESS_SUITES = ["code", "tools", "har05", "inyeccion"]
BFCL_RAPIDO = ["simple", "multiple", "parallel", "irrelevance"]

# Modos visibles. n=None = todos los ítems del dataset. «seg» = hipótesis de segundos por ítem en serie (7–14 B, M-series) cuando la
# del catálogo no vale para este método (p. ej. MMLU-Pro 0-shot con tope corto).
MODOS: dict[str, dict] = {
    "rapido": {
        "titulo": "Rápido", "presupuesto_min": 20, "think": "apagado",
        "harness": {"perfil": "rapido", "suites": HARNESS_SUITES},
        "publica": [
            {"id": "ifeval", "n": 60},
            {"id": "bfcl", "n": 60, "opciones": {"categorias": BFCL_RAPIDO}},
            {"id": "gsm8k", "n": 40, "opciones": {"num_predict": 768}},
            {"id": "mmlu_pro", "n": 60, "opciones": {"shots": 0, "num_predict": 768}, "seg": 9},
            {"id": "humanevalplus", "n": 20},
        ],
        "andromeda": {"perfil": "rapido", "ids": list(ANDROMEDA_IDS)},
    },
    "completo": {
        "titulo": "Completo", "presupuesto_min": None, "think": "ambos",
        "harness": {"perfil": "completo", "suites": HARNESS_SUITES},
        "publica": [
            {"id": "mmlu_pro", "n": 1000, "opciones": {"shots": 5}},
            {"id": "gpqa_diamond", "n": 198},
            {"id": "gsm8k", "n": None},
            {"id": "math500", "n": 500},
            {"id": "ifeval", "n": None},
            {"id": "humanevalplus", "n": None},
            {"id": "mbppplus", "n": None},
            {"id": "livecodebench", "n": None},
            {"id": "bfcl", "n": None},
            {"id": "niah", "n": None},
            {"id": "mmmu", "n": None},
            {"id": "bfcl_multi_turn", "n": None},
            {"id": "tau2", "n": None},
        ],
        "andromeda": {"perfil": "completo", "ids": list(ANDROMEDA_IDS)},
    },
    "integro": {
        "titulo": "Íntegro (avanzado: días)", "presupuesto_min": None, "think": "ambos", "avanzado": True,
        "harness": {"perfil": "completo", "suites": HARNESS_SUITES},
        "publica": [{"id": b, "n": None, **({"opciones": {"shots": 5}} if b == "mmlu_pro" else {})} for b in (
            "mmlu_pro", "gpqa_diamond", "arc_challenge", "gsm8k", "math500", "ifeval", "humanevalplus", "mbppplus", "livecodebench",
            "bfcl", "niah", "mmmu", "bfcl_multi_turn", "tau2")],
        "andromeda": {"perfil": "completo", "ids": list(ANDROMEDA_IDS)},
    },
}
OPCIONALES = ("terminal_bench", "swe_bench_verified", "aime")      # solo con --incluir (Docker / muy largos)
# Razonamiento (Completo): subconjunto representativo, mismo método que la pasada principal y comparado ÍTEM A ÍTEM con ella.
THINK_SUBCONJUNTO = {"ifeval": 120, "gsm8k": 120, "math500": 100, "gpqa_diamond": 60, "bfcl": 120}
THINK_HARNESS = {"perfil": "rapido", "suites": ["code", "tools"]}
TAREA_DE = {"ifeval": "instrucciones", "gsm8k": "matematicas", "math500": "matematicas", "gpqa_diamond": "conocimiento",
            "bfcl": "herramientas", "harness_tools": "herramientas", "harness_code": "codigo"}
THINK_REGLA = {"min_n": 20, "ganancia_min_puntos": 5.0, "coste_max_x": 4.0, "ganancia_alta_puntos": 15.0}
# Estimador: tamaño de los datasets enteros (aprox.; para n=None) y forma de la hipótesis.
N_TOTAL = {"mmlu_pro": 12032, "gpqa_diamond": 198, "arc_challenge": 1172, "gsm8k": 1319, "math500": 500, "aime": 90, "ifeval": 541,
           "humanevalplus": 164, "mbppplus": 378, "livecodebench": 300, "bfcl": 1240, "niah": 40, "mmmu": 900,
           "bfcl_multi_turn": 800, "tau2": 164, "terminal_bench": 80, "swe_bench_verified": 500}
REF_TOK_S = 32.0          # generación de la hipótesis del catálogo (7–14 B cuantizado en M-series: ≈25–40 tok/s)
THINK_COSTE_X = 3.0       # hipótesis: con razonamiento cada respuesta cuesta ~3× (se recalibra con lo medido)
CARGA_S = 20.0


def velocidad_concurrente(c: int) -> float:
    """Aceleración de c peticiones a la vez al MISMO modelo (hipótesis: Ollama agrupa, no escala lineal)."""
    return 1.0 + 0.6 * (max(1, int(c)) - 1)


# ── plan ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
def plan_modo(modo: str, *, avanzado_perfil: str | None = None, incluir: list[str] | None = None) -> dict:
    """{"modo", "harness": {perfil, suites}, "publica": [...], "andromeda": [...], "think": bool, "presupuesto_min"} (sin modelo)."""
    from eval.std import registry as R
    R.cargar_todo()
    if avanzado_perfil:
        filas = R.plan(avanzado_perfil, incluir=incluir)
        pub = [{"id": f["id"], "n": f["n"]} for f in filas if R.REGISTRO[f["id"]].seccion == "publica"]
        andr = [{"id": f["id"], "n": f["n"]} for f in filas if R.REGISTRO[f["id"]].seccion == "andromeda"]
        return {"modo": f"avanzado-{avanzado_perfil}", "titulo": f"Avanzado · perfil {avanzado_perfil}",
                "harness": {"perfil": avanzado_perfil, "suites": HARNESS_SUITES}, "publica": pub, "andromeda": andr,
                "think": False, "presupuesto_min": None}
    if modo not in MODOS:
        raise ValueError(f"modo: uno de {tuple(MODOS)}")
    M = MODOS[modo]
    pub = [json.loads(json.dumps(e)) for e in M["publica"] if e["id"] in R.REGISTRO]
    for b in incluir or []:
        if b in R.REGISTRO and b not in {e["id"] for e in pub}:
            pub.append({"id": b, "n": None if modo != "rapido" else R.REGISTRO[b].items.get("estandar")})
    perfil_a = M["andromeda"]["perfil"]
    andr = [{"id": b, "n": R.REGISTRO[b].items.get(perfil_a)} for b in M["andromeda"]["ids"] if b in R.REGISTRO]
    return {"modo": modo, "titulo": M["titulo"], "harness": dict(M["harness"]), "publica": pub, "andromeda": andr,
            "think": M["think"] == "ambos", "presupuesto_min": M["presupuesto_min"]}


def _es_externo(bid: str) -> bool:
    from eval.std import registry as R
    return any(str(r).startswith("externo:") for r in R.REGISTRO[bid].requiere)


def plan_sha(plan: dict) -> str:
    return hashlib.sha256(json.dumps(plan, sort_keys=True, default=str).encode()).hexdigest()[:12]


# ── simulador de usuario de τ²-bench (decisión 2) ──────────────────────────────────────────────────────────────────────
def ranking_simulador(instalados: list[dict], datos_perfiles: dict, *, directorio: Path = RESULTADOS) -> list[dict]:
    """Modelos instalados de clase «adaptado» (registro vigente), del mejor al peor: índice del último marcador/evaluación,
    luego éxito de tools medido para la clase, luego tamaño. FIJO para toda la ejecución (comparabilidad entre modelos)."""
    from app.core import model_class
    indices = _indices_conocidos(directorio)
    out = []
    for t in instalados:
        m = t.get("name") or t.get("model")
        if not m or _es_embedding(m):
            continue
        try:
            c = model_class.classify(m, None, data=datos_perfiles, digest=t.get("digest"))
        except Exception:                             # noqa: BLE001
            continue
        if c.get("class") != "adaptado":
            continue
        tools = None
        for v in (c.get("measures") or {}).values():
            par = (v or {}).get("tools") if isinstance(v, dict) else None
            if isinstance(par, (list, tuple)) and len(par) == 2 and par[1]:
                tools = max(tools or 0.0, par[0] / par[1])
        out.append({"modelo": m, "indice": indices.get(m), "tools": tools, "tamano": t.get("size") or 0})
    out.sort(key=lambda x: (x["indice"] if x["indice"] is not None else -1, x["tools"] if x["tools"] is not None else -1, x["tamano"]),
             reverse=True)
    return out


def elegir_simulador(medido: str, ranking: list[dict], configurado: str | None = None) -> dict:
    """→ {"modelo": str|None, "motivo": str}. Nunca el propio modelo medido."""
    if configurado and configurado != medido:
        return {"modelo": configurado, "motivo": "configurado (--usuario-tau2 / ANDROMEDA_TAU2_USUARIO)"}
    for i, r in enumerate(ranking):
        if r["modelo"] != medido:
            motivo = "mejor modelo «Adaptado a Andromeda» instalado" if i == 0 else \
                "el mejor «Adaptado a Andromeda» es el propio modelo medido: se usa el siguiente"
            if configurado == medido:
                motivo = "el configurado es el propio modelo medido: " + motivo
            return {"modelo": r["modelo"], "motivo": motivo}
    return {"modelo": None, "motivo": "no hay otro modelo «Adaptado a Andromeda» instalado para simular al usuario: τ²-bench no "
                                      "disponible (no se usa el propio modelo; clasifica otro con el modo Rápido)"}


def _es_embedding(m: str) -> bool:
    return bool(re.search(r"embed|bge|nomic|mxbai|minilm|e5-|gte-|rerank|arctic-embed|granite-embedding", m, re.I))


def _indices_conocidos(directorio: Path) -> dict:
    out: dict = {}
    for p in sorted(Path(directorio).glob("evaluacion-*.json")) + sorted(Path(directorio).glob("scorecard-*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        sc = d.get("marcador") if "marcador" in d else d
        for m, x in ((sc or {}).get("modelos") or {}).items():
            v = ((x or {}).get("indice") or {}).get("valor")
            if isinstance(v, (int, float)):
                out[m] = v
    return out


# ── razonamiento: análisis y recomendación (decisión 3) ─────────────────────────────────────────────────────────────
def _por_item(r: dict) -> dict:
    return {str(f.get("id")): bool(f.get("ok")) for f in (r or {}).get("items") or [] if f is not None}


def _seg_item(r: dict) -> float | None:
    n = (r or {}).get("n_items") or 0
    return round(r["segundos"] / n, 3) if n and r.get("segundos") is not None else None


def _gen_item(r: dict) -> float | None:
    i = (r or {}).get("inferencia") or {}
    n = (r or {}).get("n_items") or 0
    return round(i["generacion_tokens"] / n, 1) if n and i.get("generacion_tokens") else None


def _energia_item(r: dict) -> float | None:
    e = ((r or {}).get("recursos") or {}).get("energia_j")
    n = (r or {}).get("n_items") or 0
    return round(e / n, 2) if n and isinstance(e, (int, float)) else None


def _harness_pares(us_sin: list[dict], us_con: list[dict], suite: str, modelo: str) -> dict:
    try:
        from eval.harness_multi import no_aplica
    except Exception:                                 # noqa: BLE001
        def no_aplica(u):
            return False

    def mapa(us):
        d = {}
        for u in sorted(us, key=lambda x: x.get("rep") or 0):       # la primera repetición de cada (tarea, modo)
            if u.get("modelo") == modelo and u.get("suite") == suite and not no_aplica(u) and not u.get("adaptativa"):
                d.setdefault((u.get("tarea"), u.get("tool_mode")), u)
        return d
    a, b = mapa(us_sin), mapa(us_con)
    comunes = sorted(set(a) & set(b), key=str)
    if not comunes:
        return {}

    def seg(d):
        xs = [float(d[k].get("segundos") or 0) for k in comunes]
        return round(sum(xs) / len(xs), 3)

    def gen(d):
        xs = [int(d[k].get("tokens_salida") or 0) for k in comunes]
        return round(sum(xs) / len(xs), 1) if any(xs) else None
    return {"n": len(comunes), "k_sin": sum(bool(a[k].get("exito")) for k in comunes), "k_con": sum(bool(b[k].get("exito")) for k in comunes),
            "seg_item_sin": seg(a), "seg_item_con": seg(b), "gen_item_sin": gen(a), "gen_item_con": gen(b),
            "energia_item_sin": None, "energia_item_con": None}


def comparar_think(sin: dict, con: dict, *, harness_sin: list[dict] | None = None, harness_con: list[dict] | None = None,
                   modelo: str = "") -> dict:
    """Pasada principal (sin razonamiento) vs subconjunto con razonamiento, ítem a ítem → por benchmark y por tipo de tarea, con la
    decisión («activar» / «apagar» / «sin_evidencia») según THINK_REGLA (ganancia en puntos y coste en tiempo)."""
    por_bench: dict = {}
    for bid, rc in (con or {}).items():
        rs = (sin or {}).get(bid)
        if not rs or rs.get("estado") != "ok" or (rc or {}).get("estado") != "ok":
            continue
        a, b = _por_item(rs), _por_item(rc)
        comunes = [i for i in b if i in a]
        if not comunes:
            continue
        por_bench[bid] = {"n": len(comunes), "k_sin": sum(a[i] for i in comunes), "k_con": sum(b[i] for i in comunes),
                          "seg_item_sin": _seg_item(rs), "seg_item_con": _seg_item(rc), "gen_item_sin": _gen_item(rs),
                          "gen_item_con": _gen_item(rc), "energia_item_sin": _energia_item(rs), "energia_item_con": _energia_item(rc)}
    for suite, bid in (("tools", "harness_tools"), ("code", "harness_code")):
        p = _harness_pares(harness_sin or [], harness_con or [], suite, modelo)
        if p:
            por_bench[bid] = p
    for v in por_bench.values():
        v["puntos_sin"] = round(100 * v["k_sin"] / v["n"], 1)
        v["puntos_con"] = round(100 * v["k_con"] / v["n"], 1)
        v["ganancia_puntos"] = round(v["puntos_con"] - v["puntos_sin"], 1)
        v["coste_tiempo_x"] = round(v["seg_item_con"] / v["seg_item_sin"], 2) if v.get("seg_item_sin") and v.get("seg_item_con") else None
        v["coste_energia_x"] = (round(v["energia_item_con"] / v["energia_item_sin"], 2)
                                if v.get("energia_item_sin") and v.get("energia_item_con") else None)
    por_tarea: dict = {}
    for bid, v in por_bench.items():
        t = TAREA_DE.get(bid)
        if not t:
            continue
        acc = por_tarea.setdefault(t, {"benchmarks": [], "n": 0, "k_sin": 0, "k_con": 0, "_ts": 0.0, "_tc": 0.0, "_es": 0.0, "_ec": 0.0})
        acc["benchmarks"].append(bid)
        acc["n"] += v["n"]
        acc["k_sin"] += v["k_sin"]
        acc["k_con"] += v["k_con"]
        acc["_ts"] += (v.get("seg_item_sin") or 0) * v["n"]
        acc["_tc"] += (v.get("seg_item_con") or 0) * v["n"]
        acc["_es"] += (v.get("energia_item_sin") or 0) * v["n"]
        acc["_ec"] += (v.get("energia_item_con") or 0) * v["n"]
    for t, acc in por_tarea.items():
        ts, tc, es, ec = acc.pop("_ts"), acc.pop("_tc"), acc.pop("_es"), acc.pop("_ec")
        acc["ganancia_puntos"] = round(100 * (acc["k_con"] - acc["k_sin"]) / acc["n"], 1) if acc["n"] else None
        acc["coste_tiempo_x"] = round(tc / ts, 2) if ts and tc else None
        acc["coste_energia_x"] = round(ec / es, 2) if es and ec else None
        acc.update(decidir_think(acc["n"], acc["ganancia_puntos"], acc["coste_tiempo_x"]))
    return {"por_benchmark": por_bench, "por_tarea": por_tarea, "regla": dict(THINK_REGLA)}


def decidir_think(n: int, ganancia: float | None, coste_x: float | None, regla: dict | None = None) -> dict:
    R = {**THINK_REGLA, **(regla or {})}
    if not n or n < R["min_n"] or ganancia is None:
        return {"decision": "sin_evidencia", "motivo": f"muestra pequeña (n={n} < {R['min_n']})"}
    cx = f"{coste_x:.1f}×" if coste_x else "?"
    if ganancia >= R["ganancia_min_puntos"] and (coste_x is None or coste_x <= R["coste_max_x"] or ganancia >= R["ganancia_alta_puntos"]):
        return {"decision": "activar", "motivo": f"+{ganancia:.1f} puntos con razonamiento a un coste de {cx} en tiempo"}
    return {"decision": "apagar", "motivo": f"{ganancia:+.1f} puntos con razonamiento a un coste de {cx}: no compensa"}


def aplicar_think(perfiles: Path, modelo: str, analisis: dict, *, digest: str | None = None) -> dict:
    """Guarda la recomendación (con su evidencia) en la ficha del modelo (`harness.think`): revisable a mano."""
    from app.core import model_class
    por = {t: {k: v for k, v in x.items() if k in ("decision", "motivo", "ganancia_puntos", "coste_tiempo_x", "coste_energia_x", "n",
                                                    "benchmarks")}
           for t, x in (analisis.get("por_tarea") or {}).items()}
    return model_class.registrar_think(perfiles, modelo, {"por_tarea": por, "digest": digest, "fuente": "eval.evaluar --modo completo"})


# ── estimador (telemetría guardada → hipótesis por tamaño) ─────────────────────────────────────────────────────────────
def _params_b(ficha: dict) -> float | None:
    m = re.match(r"\s*([\d.]+)\s*([BbMm])", str((ficha or {}).get("parametros") or ""))
    if m:
        v = float(m.group(1))
        return v / 1000 if m.group(2).lower() == "m" else v
    gb = (ficha or {}).get("tamano_gb")
    return round(float(gb) / 0.6, 1) if gb else None


def _params_de_nombre(modelo: str) -> float | None:
    m = re.search(r"[:\-_](\d+(?:\.\d+)?)b\b", modelo.lower())
    return float(m.group(1)) if m else None


def telemetria(modelo: str, directorio: Path = RESULTADOS) -> dict:
    """Lo ya medido para `modelo` en eval/results: segundos por ítem (en serie) por benchmark, segundos por unidad por suite del
    banco y tok/s de generación. Lo más reciente manda."""
    seg_bench: dict = {}
    pared: dict = {}                                  # LOTE-R5-EVAL: suites propias (corren A LA VEZ): pared real con su n
    medido: dict = {}                                 # LOTE-R5-EVAL: duración REAL del modelo por modo en evaluaciones anteriores
    gn = gs = 0.0
    for p in sorted(Path(directorio).glob("escala-*.json")) + sorted(Path(directorio).glob("evaluacion-*.json")):
        if p.name.endswith("-think.json"):
            continue
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        blq = ((d.get("modelos") or {}).get(modelo) or {})
        if d.get("herramienta") == "eval.evaluar" and blq.get("estado") == "medido" and blq.get("segundos") and not blq.get("de_cache"):
            pub_ok = any(r.get("seccion") == "publica" and r.get("estado") == "ok" for r in (blq.get("benchmarks") or {}).values())
            medido[d.get("modo")] = {"segundos": float(blq["segundos"]), "tiempos": blq.get("tiempos_partes") or {},
                                     "publica_medida": pub_ok, "fichero": p.name}
        for bid, r in (blq.get("benchmarks") or {}).items():
            if r.get("estado") == "ok" and r.get("n_items") and r.get("segundos"):
                seg_bench[bid] = round(r["segundos"] / r["n_items"] * velocidad_concurrente(r.get("concurrencia") or 1), 3)
                if r.get("seccion") == "andromeda":
                    pared[bid] = (float(r["segundos"]), int(r["n_items"]))
                i = r.get("inferencia") or {}
                if i.get("generacion_tokens") and i.get("generacion_s"):
                    gn, gs = gn + i["generacion_tokens"], gs + i["generacion_s"]
    seg_suite: dict = {}
    por_perfil: dict = {}
    for p in sorted(Path(directorio).glob("harness-multi-*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        acc: dict = {}
        for u in d.get("unidades") or []:
            if u.get("modelo") != modelo or u.get("de_cache"):
                continue
            if u.get("segundos") is not None:
                acc.setdefault(u.get("suite"), []).append(float(u["segundos"]))
            i = u.get("inferencia") or {}
            if i.get("generacion_tokens") and i.get("generacion_s"):
                gn, gs = gn + i["generacion_tokens"], gs + i["generacion_s"]
        perfil = ((d.get("parametros") or {}).get("perfil")) or "completo"
        for s, xs in acc.items():
            # LOTE-R5-EVAL: MEDIANA (las unidades que agotan el tope de 600 s no inflan el coste de las demás) y por perfil
            v = round(statistics.median(xs), 2)
            seg_suite[s] = v
            por_perfil.setdefault(perfil, {})[s] = v
    return {"seg_item": seg_bench, "seg_unidad": seg_suite, "seg_unidad_perfil": por_perfil, "gen_tok_s": round(gn / gs, 1) if gs else None,
            "pared_suite": pared, "medido": medido}


def factor_modelo(modelo: str, ficha: dict | None, tel: dict) -> tuple[float, str]:
    """Cuánto más lento (>1) o rápido (<1) que la hipótesis del catálogo. Telemetría de tok/s > tamaño > 1."""
    if tel.get("gen_tok_s"):
        return round(max(0.2, min(8.0, REF_TOK_S / tel["gen_tok_s"])), 2), f"telemetría ({tel['gen_tok_s']} tok/s)"
    pb = _params_b(ficha or {}) or _params_de_nombre(modelo)
    if pb:
        # LOTE-R5-EVAL: sublineal (exponente 0,75): el 26-nov los de 24–40 B (MoE) tardaron 3–9 min, no 45–70 como decía pb/10
        return round(max(0.3, min(6.0, (pb / 10.0) ** 0.75)), 2), f"hipótesis por tamaño ({pb:g} B)"
    return 1.0, "hipótesis (tamaño desconocido: 7–14 B)"


def estimar_modelo(plan: dict, modelo: str, *, ficha: dict | None = None, directorio: Path = RESULTADOS, concurrencia: int = 2,
                   piensa: bool | None = None, base_datos: Path | None = None) -> dict:
    """Segundos estimados por parte (harness, publica, andromeda, think, externos) y total, para UN modelo y un plan.
    LOTE-R5-EVAL (recalibrado con el 26-nov): (1) si hay una evaluación real anterior del mismo modo, su duración (por partes si se
    guardó) manda; (2) la escala pública sin datasets descargados cuesta 0 (queda «no disponible»); (3) coste por unidad del banco =
    MEDIANA de lo medido, del mismo perfil si lo hay; (4) suites propias concurrentes: manda la más larga, no la suma."""
    from eval import harness_perfiles as hp
    from eval.std import registry as R
    R.cargar_todo()
    sin_datos: list[str] = []
    tel0 = telemetria(modelo, directorio)
    _prev0 = (tel0.get("medido") or {}).get(plan.get("modo")) or {}
    previo_sin_publica = bool(_prev0) and not _prev0.get("publica_medida")
    tel = telemetria(modelo, directorio)
    f, fuente = factor_modelo(modelo, ficha, tel)
    vel = velocidad_concurrente(concurrencia)
    usadas_tel = 0
    # 1. banco de Andromeda
    prev = hp.unidades_previstas(plan["harness"]["perfil"], suites=plan["harness"]["suites"], modos=["native", "structured"],
                                 n_items={"code": 6, "tools": 61, "har05": 5, "inyeccion": 1})
    harness = 0.0
    seg_u = {**tel["seg_unidad"], **(tel.get("seg_unidad_perfil") or {}).get(plan["harness"]["perfil"], {})}
    for s, n in prev.items():
        seg = seg_u.get(s)
        usadas_tel += bool(seg)
        seg = seg if seg else hp.SEG_UNIDAD.get(s, hp.SEG_UNIDAD["_externa"]) * f
        harness += n * seg / (vel if s == "tools" else 1.0)
    if hp.PERFILES[plan["harness"]["perfil"]]["rep_extra_max"]:
        harness *= 1.12

    def seg_bench(e: dict) -> float:
        nonlocal usadas_tel
        b = R.REGISTRO[e["id"]]
        n = e["n"] if e["n"] is not None else N_TOTAL.get(e["id"], 100)
        if b.seg_por_item == 0:
            return 0.0
        if b.datasets and not all(_dataset_disponible(ds, base_datos, previo_sin_publica) for ds in b.datasets):
            sin_datos.append(e["id"])                 # LOTE-R5-EVAL: sin datasets queda «no disponible» en 0 s (26-nov: 5 de 5)
            return 0.0
        s = tel["seg_item"].get(e["id"])
        usadas_tel += bool(s)
        s = s if s else float(e.get("seg") or b.seg_por_item) * f
        return n * s
    caps = (ficha or {}).get("capacidades")
    vision = isinstance(caps, list) and "vision" in caps
    pub = sum(seg_bench(e) for e in plan["publica"] if not _es_externo(e["id"]) and (e["id"] != "mmmu" or vision)) / vel
    ext = sum(seg_bench(e) for e in plan["publica"] if _es_externo(e["id"]) and _externo_instalado(e["id"]))
    ext_si = sum(seg_bench(e) for e in plan["publica"] if _es_externo(e["id"]))
    # suites propias: van A LA VEZ. Con pared real medida (ya incluye la concurrencia y la contención reales) manda la más larga;
    # las que no tienen telemetría, con la hipótesis repartida entre las peticiones a la vez.
    pared_tel, hip = [], 0.0
    for e in plan["andromeda"]:
        pm = (tel.get("pared_suite") or {}).get(e["id"])
        n_e = e["n"] if e["n"] is not None else N_TOTAL.get(e["id"], 100)
        if pm and pm[1]:
            usadas_tel += 1
            pared_tel.append(pm[0] * n_e / pm[1])
        else:
            hip += seg_bench(e)
    andr = max(max(pared_tel, default=0.0), hip / vel)
    think = 0.0
    if plan.get("think") and piensa:
        think = sum(n * (tel["seg_item"].get(b) or R.REGISTRO[b].seg_por_item * f) * THINK_COSTE_X
                    for b, n in THINK_SUBCONJUNTO.items() if b in R.REGISTRO and any(e["id"] == b for e in plan["publica"])) / vel
        tp = hp.unidades_previstas(THINK_HARNESS["perfil"], suites=THINK_HARNESS["suites"], modos=["native", "structured"],
                                   n_items={"code": 6, "tools": 61})
        think += sum(n * (tel["seg_unidad"].get(s) or hp.SEG_UNIDAD[s] * f) * THINK_COSTE_X / (vel if s == "tools" else 1.0)
                     for s, n in tp.items())
    total = harness + pub + andr + think + ext + CARGA_S
    calibrado = None
    previo = (tel.get("medido") or {}).get(plan.get("modo"))
    if previo and previo.get("segundos"):
        # LOTE-R5-EVAL: hay una evaluación REAL anterior del mismo modo para este modelo → su duración manda (incluye la concurrencia,
        # las esperas y lo que el cribado se ahorró). 26-nov: estimado 4,3 h, real ~1 h. Se suma lo que entonces no se midió
        # (escala pública sin datasets) si ahora sí se va a medir.
        t = previo.get("tiempos") or {}
        if t:
            base_h = float(t.get("harness") or 0)
            base_a = float(t.get("andromeda") or 0) if "andromeda" in t else None
            base_p = float(t.get("publica") or 0) if previo.get("publica_medida") and "publica" in t else pub
            harness = base_h or harness
            andr = andr if base_a is None else base_a
            pub = base_p
            total = harness + pub + andr + think + ext + CARGA_S
        else:
            total = float(previo["segundos"]) + (0.0 if previo.get("publica_medida") else pub) + think + ext
            resto = float(previo["segundos"]) - CARGA_S - (pub if previo.get("publica_medida") else 0.0)
            if harness + andr > 0 and resto > 0:      # partes coherentes con la duración real (solo se guardó el total)
                k = resto / (harness + andr)
                harness, andr = harness * k, andr * k
        calibrado = previo.get("fichero")
    obj = plan.get("presupuesto_min")
    fuente_txt = fuente if not usadas_tel else f"telemetría guardada ({usadas_tel} partes) + {fuente}"
    if calibrado:
        fuente_txt = f"duración real medida ({calibrado})" + (f" + {fuente}" if pub or think or ext else "")
    return {"modelo": modelo, "factor": f, "fuente": fuente_txt,
            "segundos": {"harness": round(harness), "publica": round(pub), "andromeda": round(andr), "think": round(think),
                         "externos": round(ext)},
            "minutos": round(total / 60, 1), "externos_si_instalados_min": round(ext_si / 60, 1),
            "objetivo_min": obj, "sobre_objetivo": bool(obj and total > obj * 60), "concurrencia": concurrencia,
            "sin_datasets": sorted(set(sin_datos)), "calibrado_con": calibrado}


def _dataset_disponible(ds: str, base: Path | None = None, previo_sin_publica: bool = False) -> bool:
    """¿Se medirá este dataset? Con la carpeta de datos creada, lo dice su lock. Sin carpeta no se sabe: se cuenta (el doble clic ofrece
    descargarlos) salvo que la evaluación anterior de este modelo ya los diera por «no disponibles» (evidencia de que siguen sin estar)."""
    try:
        from eval.std import datasets as D
        carpeta = Path(base) if base else D.carpeta_datos()
        if not carpeta.exists():
            return not previo_sin_publica
        return bool(D.estado(ds, carpeta).get("disponible"))
    except Exception:                                 # noqa: BLE001
        return not previo_sin_publica


def _externo_instalado(bid: str) -> bool:
    import shutil
    try:
        from eval.std import externos as EXT
        return bool(shutil.which(EXT.config()[bid]["cli"]))
    except Exception:                                 # noqa: BLE001
        return False


def _fmt_min(m: float | None) -> str:
    if m is None:
        return "—"
    if m < 1:
        return "<1 min"
    return f"{m:.0f} min" if m < 90 else f"{m / 60:.1f} h"


def tabla_estimacion(modelos: list[str], *, fichas: dict | None = None, directorio: Path = RESULTADOS, concurrencia: int = 2,
                     modos: tuple[str, ...] = MODOS_VISIBLES, incluir: list[str] | None = None) -> tuple[str, dict]:
    planes = {m: plan_modo(m, incluir=incluir) for m in modos}
    filas, datos = [], {}
    cab = "| modelo | fuente | " + " | ".join(MODOS[m]["titulo"] for m in modos) + " |"
    filas += [cab, "|---|---|" + "---|" * len(modos)]
    for mod in modelos:
        ficha = (fichas or {}).get(mod) or {}
        caps = ficha.get("capacidades")
        piensa = ("thinking" in caps) if isinstance(caps, list) else _piensa_por_nombre(mod)
        est = {m: estimar_modelo(planes[m], mod, ficha=ficha, directorio=directorio, concurrencia=concurrencia, piensa=piensa) for m in modos}
        datos[mod] = est
        celdas = []
        for m in modos:
            e = est[m]
            txt = f"~{_fmt_min(e['minutos'])}"
            notas = []
            if e["segundos"]["think"]:
                notas.append(f"incl. razonamiento ~{_fmt_min(e['segundos']['think'] / 60)}")
            if e["sobre_objetivo"]:
                notas.append(f"por encima del objetivo de {e['objetivo_min']} min")
            if e["externos_si_instalados_min"] and not e["segundos"]["externos"]:
                notas.append(f"+ externos ~{_fmt_min(e['externos_si_instalados_min'])} si instalas τ²/BFCL-MT")
            celdas.append(txt + (f" ({'; '.join(notas)})" if notas else ""))
        filas.append(f"| {mod} | {est[modos[0]]['fuente']} | " + " | ".join(celdas) + " |")
    total = {m: round(sum(datos[x][m]["minutos"] for x in datos), 1) for m in modos}
    filas.append("| **total** | | " + " | ".join(f"~{_fmt_min(total[m])}" for m in modos) + " |")
    pie = (f"\nConcurrencia supuesta: {concurrencia} (mismo modelo). Lo ya medido y en caché no se repite. ESTIMACIÓN: se recalibra "
           "sola con la telemetría de cada ejecución (eval/results).")
    return "\n".join(filas) + pie, datos


def _piensa_por_nombre(m: str) -> bool:
    try:
        from app.core import reasoning
        return reasoning.supports_thinking(m)
    except Exception:                                 # noqa: BLE001
        return False


# ── dependencias (reales u ollama falso en los tests) ──────────────────────────────────────────────────────────────────
@dataclass
class Deps:
    proveedor: str                                          # "ollama" | "simulado"
    preparar: Callable[[str], dict]                         # ficha (digest, capacidades, no_instalado…)
    fabrica: Callable[[str], Callable]                      # modelo → chat(msgs, opts) (atiende think_level y num_predict)
    harness: Callable[..., Any]                             # async (modelo, *, perfil, suites, salida, think) → res de harness_multi
    instalados: Callable[[], list[dict]] = lambda: []
    lease: Callable[[str, int], Any] = lambda m, c: contextlib.nullcontext()
    liberar: Callable[[str], Any] = lambda m: None
    perfiles: Path | None = None
    concurrencia: int = 1
    base: str | None = None
    monitor: Any = None
    num_ctx: int | None = None
    log: Callable[[str], None] = print
    extra: dict = field(default_factory=dict)


def _guardar(p: Path, obj: dict) -> None:
    from app.core.fsutil import atomic_write_text
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(p, json.dumps(obj, ensure_ascii=False, indent=1))


def _leer(p: Path) -> dict | None:
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _huellas_datasets() -> dict:
    try:
        from eval.std import datasets as D
        return {ds: (D.estado(ds) or {}).get("huella") for ds in D.CATALOGO}
    except Exception:                                 # noqa: BLE001
        return {}


_CODIGO_EVALUADO = ("backend/app/agent", "backend/app/memory", "backend/app/context", "backend/app/inference",
                    "backend/app/core/prompt_builder.py", "backend/app/core/workspace.py", "backend/app/docspec",
                    "eval/harness_multi.py", "eval/andromeda_suites")


def huella_codigo(raiz: Path | None = None) -> str:
    """Huella del código que se está evaluando (agente, memoria, contexto, bancos): si cambia el harness, la caché no vale."""
    base = raiz or Path(__file__).resolve().parent.parent
    h = hashlib.sha256()
    for rel in _CODIGO_EVALUADO:
        p = base / rel
        for f in sorted([p] if p.is_file() else p.rglob("*.py")):
            if "__pycache__" in f.parts:
                continue
            h.update(str(f.relative_to(base)).encode())
            h.update(f.read_bytes())
    return h.hexdigest()[:16]


def clave_modelo(plan: dict, ficha: dict, *, parametros: dict) -> str | None:
    """Clave de caché de la evaluación de UN modelo: digest + plan + datasets + bancos del harness + versión del harness."""
    if not ficha.get("digest"):
        return None
    from eval import harness_perfiles as hp
    try:
        from eval.harness_multi import tareas_sha
        bancos = tareas_sha()
    except Exception:                                 # noqa: BLE001
        bancos = {}
    return hp.clave_cache(digest=ficha["digest"], tareas={"plan": plan_sha(plan), "datasets": _huellas_datasets(), "bancos": bancos,
                                                          "evaluar": VERSION, "codigo": huella_codigo()}, perfil=f"evaluar-{plan['modo']}", parametros=parametros)


async def evaluar(modelos: list[str], plan: dict, deps: Deps, *, salida: Path, partes: set[str] | None = None,
                  usuario_tau2: str | None = None, aplicar_clase: bool = True, aplicar_think_rec: bool = False,
                  cache_dir: Path | None = None, forzar: bool = False, base_datos: Path | None = None,
                  directorio: Path = RESULTADOS, eta: dict | None = None) -> dict:
    """Evalúa los modelos UNO DETRÁS DE OTRO con todas sus partes seguidas. Reanudable: guarda tras cada benchmark/parte."""
    from eval.std import cli as STD
    partes = set(partes or ("harness", "publica", "andromeda", "think", "externos"))
    log = deps.log
    previo = _leer(salida)
    if previo and previo.get("plan_sha") not in (None, plan_sha(plan)):
        raise ValueError(f"{salida.name} es de otro plan (modo/opciones distintos): usa --salida <otro>.json o --nuevo")
    try:
        from eval.harness_multi import hardware
        hw = hardware()
    except Exception:                                 # noqa: BLE001
        hw = {}
    res = previo or {"version": VERSION, "herramienta": "eval.evaluar", "modo": plan["modo"], "titulo": plan["titulo"],
                     "perfil": f"evaluar-{plan['modo']}", "plan_sha": plan_sha(plan), "plan": plan, "proveedor": deps.proveedor,
                     "fecha": time.strftime("%Y-%m-%d %H:%M"), "hardware": hw, "modelos": {}, "orden": [],
                     "huella_codigo": huella_codigo()}                 # ENV-MLOPS-03: histórico comparable (mlops/eval_history.py)
    perfil_std = f"evaluar-{plan['modo']}"
    datos_perf = {}
    if deps.perfiles:
        from app.core import model_class
        datos_perf = model_class._load(Path(deps.perfiles))
    hay_tau2 = any(e["id"] == "tau2" for e in plan["publica"])
    ranking = ranking_simulador(deps.instalados(), datos_perf, directorio=directorio) if hay_tau2 else []
    configurado = usuario_tau2 or os.environ.get("ANDROMEDA_TAU2_USUARIO") or None
    if hay_tau2:
        res["tau2_simulador"] = {"regla": "mejor «Adaptado a Andromeda» instalado distinto del medido; fijo en toda la ejecución",
                                 "configurado": configurado, "ranking": [r["modelo"] for r in ranking]}
    fab_sin = _con_nivel(deps.fabrica, "low")
    harness_salida = salida.with_name(salida.stem.replace("evaluacion-", "harness-multi-") + ".json")
    think_salida = salida.with_name(salida.stem + "-think.json")
    think_harness = salida.with_name(salida.stem.replace("evaluacion-", "think-harness-") + ".json")
    res["harness_multi"] = harness_salida.name
    _guardar(salida, res)

    t_inicio = time.monotonic()
    for idx, m in enumerate(modelos):
        if eta:
            quedan = sum(eta.get(x) or 0 for x in modelos[idx:])
            log(f"ETA ~{_fmt_min(quedan)} para {len(modelos) - idx} modelo(s) · transcurrido {_fmt_min((time.monotonic() - t_inicio) / 60)}")
        t_modelo = time.monotonic()
        ficha = deps.preparar(m) or {}
        bloque = res["modelos"].setdefault(m, {"ficha": {}, "benchmarks": {}, "partes": {}})
        bloque["ficha"].update({k: v for k, v in ficha.items() if k != "no_instalado"})
        if ficha.get("no_instalado"):
            bloque["estado"] = "no_instalado"
            log(f"{m}: no instalado, se salta")
            _guardar(salida, res)
            continue
        if m not in res["orden"]:
            res["orden"].append(m)
        caps = ficha.get("capacidades")
        piensa = ("thinking" in caps) if isinstance(caps, list) else False
        try:
            from app.core import reasoning
            if isinstance(caps, list):
                reasoning.register_thinking(m, piensa)
        except Exception:                             # noqa: BLE001
            pass
        params = {"num_ctx": deps.num_ctx, "partes": sorted(partes), "usuario_tau2": configurado}
        clave = None if deps.proveedor != "ollama" else clave_modelo(plan, ficha, parametros=params)
        if clave and not forzar and cache_dir and partes >= {"harness", "publica", "andromeda"}:
            from eval import harness_perfiles as hp
            hit = hp.leer_cache(cache_dir, f"evaluar-{m}", clave)
            if hit:
                bloque.update(hit["estado"])
                bloque["de_cache"] = True
                bloque["estado"] = "medido"
                log(f"{m}: en caché (mismo digest, plan y datasets): no se vuelve a medir · --forzar para rehacer")
                _guardar(salida, res)
                continue
        bloque["estado"] = "en_curso"
        log(f"\n== {m} · {plan['titulo']} ==")
        # 1. banco de Andromeda (code, tools, HAR-05, inyección) — el modelo queda cargado para lo siguiente
        tiempos = bloque.setdefault("tiempos_partes", {})   # LOTE-R5-EVAL: pared real por parte → el estimador se recalibra con ella
        if "harness" in partes and bloque["partes"].get("harness") != "hecho":
            t_parte = time.monotonic()
            rh = await deps.harness(m, perfil=plan["harness"]["perfil"], suites=plan["harness"]["suites"], salida=harness_salida,
                                    think=False)
            est = ((rh or {}).get("modelos") or {}).get(m) or {}
            if isinstance(est.get("clase"), dict):
                bloque["clase"] = est["clase"]
                if aplicar_clase and deps.proveedor == "ollama" and deps.perfiles:
                    from app.core import model_class
                    model_class.registrar(Path(deps.perfiles), m, est["clase"])
                    bloque["clase_aplicada"] = True
            bloque["partes"]["harness"] = "hecho"
            tiempos["harness"] = round(time.monotonic() - t_parte, 1)
            _guardar(salida, res)
        # 2 y 3. escala pública + suites propias, bajo UN lease del mismo modelo (concurrencia sin otro LLM)
        internos = [e for e in plan["publica"] if not _es_externo(e["id"])]
        externos = [e for e in plan["publica"] if _es_externo(e["id"])]
        opciones = {"num_ctx": deps.num_ctx, "think": "low", "harness_multi": str(harness_salida), "concurrencia": deps.concurrencia,
                    "ollama_url": deps.base}
        if "publica" not in partes:
            pl_pub = []
        elif plan.get("presupuesto_min"):
            pl_pub = _con_topes(internos, m, ficha, directorio, deps.concurrencia)
        else:                                         # Completo: muestra entera, sin topes (método oficial)
            pl_pub = [{k: v for k, v in e.items() if k != "seg"} for e in internos]
        pl_and = [dict(e) for e in plan["andromeda"]] if "andromeda" in partes else []
        if pl_pub or pl_and:
            # LOTE-R5-EVAL: las suites propias usan el modo de herramientas del perfil/clase del modelo (como el harness y producción)
            modo_and, motivo_modo = modo_suites(bloque, ficha)
            reg_modo: dict = {"tool_mode": modo_and}
            from eval.andromeda_suites.comun import chat_con_modo
            from eval import harness_multi as hm_energia

            def fab_and(_m, _f=fab_sin, _r=reg_modo):
                return chat_con_modo(_f(_m), _r["tool_mode"], registro=_r)

            def lanzar(items, fab=fab_sin):
                return STD.ejecutar([m], perfil_std, fabrica=fab, opciones=opciones, salida=salida, base_datos=base_datos,
                                    previo=res, preparar_modelo=lambda _m: bloque["ficha"], monitor=deps.monitor, log=log,
                                    plan_items=items)
            antes_and = {e["id"]: id(bloque["benchmarks"].get(e["id"])) for e in pl_and}
            async with deps.lease(m, deps.concurrencia):
                if pl_pub:
                    t_parte = time.monotonic()
                    await lanzar(pl_pub)
                    tiempos["publica"] = round(time.monotonic() - t_parte, 1)
                if pl_and:                            # suites propias A LA VEZ (cada una en serie; el lease limita lo que va al modelo)
                    t_parte = time.monotonic()
                    await asyncio.gather(*(lanzar([e], fab_and) for e in pl_and))
                    tiempos["andromeda"] = round(time.monotonic() - t_parte, 1)
            nuevos = [bloque["benchmarks"][e["id"]] for e in pl_and
                      if e["id"] in bloque["benchmarks"] and id(bloque["benchmarks"][e["id"]]) != antes_and.get(e["id"])]
            anotar_modo_suites(nuevos, reg_modo, motivo_modo)
            hm_energia.repartir_energia_concurrente(nuevos)   # las suites corren A LA VEZ: la energía de la ventana no se cuenta 5 veces
            if "publica" in partes:
                bloque["partes"]["publica"] = "hecho"
            if "andromeda" in partes:
                bloque["partes"]["andromeda"] = "hecho"
            _guardar(salida, res)
        # 4. razonamiento con y sin (Completo, modelos con «thinking»)
        if plan.get("think") and "think" in partes:
            if not piensa:
                bloque["think"] = {"medido": False, "motivo": "el modelo no declara «thinking» en /api/show"}
            elif bloque.get("think", {}).get("medido") is not True:
                prev_t = _leer(think_salida) or {"modelos": {}}
                sub = [{**{k: v for k, v in e.items() if k not in ("n", "seg")}, "n": THINK_SUBCONJUNTO[e["id"]]}
                       for e in internos if e["id"] in THINK_SUBCONJUNTO]
                async with deps.lease(m, deps.concurrencia):
                    await STD.ejecutar([m], perfil_std + "-think", fabrica=_con_nivel(deps.fabrica, "high"), opciones={**opciones, "think": "high"},
                                       salida=think_salida, base_datos=base_datos, previo=prev_t,
                                       preparar_modelo=lambda _m: bloque["ficha"], monitor=deps.monitor, log=log, plan_items=sub)
                rt = _leer(think_salida) or prev_t
                hs = (_leer(harness_salida) or {}).get("unidades") or []
                hc_res = await deps.harness(m, perfil=THINK_HARNESS["perfil"], suites=THINK_HARNESS["suites"], salida=think_harness,
                                            think=True)
                hc = (hc_res or {}).get("unidades") or []
                an = comparar_think(bloque["benchmarks"], ((rt.get("modelos") or {}).get(m) or {}).get("benchmarks") or {},
                                    harness_sin=hs, harness_con=hc, modelo=m)
                bloque["think"] = {"medido": True, **an, "ficheros": [think_salida.name, think_harness.name]}
                if aplicar_think_rec and deps.perfiles and deps.proveedor == "ollama":
                    aplicar_think(Path(deps.perfiles), m, an, digest=ficha.get("digest"))
                    bloque["think"]["aplicado"] = True
                _guardar(salida, res)
        # 5. externos al final (τ² alterna agente y simulador: puede recargar modelos fuera del cerrojo de este proceso)
        if externos and "externos" in partes:
            pl_ext = []
            for e in externos:
                e = dict(e)
                if e["id"] == "tau2":
                    sim = elegir_simulador(m, ranking, configurado)
                    bloque["tau2_simulador"] = sim
                    if sim["modelo"]:
                        e["opciones"] = {**(e.get("opciones") or {}), "usuario_tau2": sim["modelo"]}
                    else:
                        e["no_disponible"] = sim["motivo"]
                pl_ext.append(e)
            await STD.ejecutar([m], perfil_std, fabrica=fab_sin, opciones=opciones, salida=salida, base_datos=base_datos,
                               previo=res, preparar_modelo=lambda _m: bloque["ficha"], monitor=deps.monitor, log=log,
                               plan_items=pl_ext)
            bloque["partes"]["externos"] = "hecho"
        await _maybe(deps.liberar(m))
        bloque["estado"] = "medido"
        bloque["segundos"] = round(bloque.get("segundos", 0) + time.monotonic() - t_modelo, 1)
        if clave and cache_dir:
            from eval import harness_perfiles as hp
            hp.escribir_cache(cache_dir, f"evaluar-{m}", clave, {k: v for k, v in bloque.items() if k not in ("de_cache",)}, [])
        _guardar(salida, res)
    res["fecha_fin"] = time.strftime("%Y-%m-%d %H:%M")
    _guardar(salida, res)
    return res


def modo_suites(bloque: dict, ficha: dict) -> tuple[str, str]:
    """LOTE-R5-EVAL · modo de herramientas de las suites propias (skills, mcp, artefactos, seguridad…): el del runtime y la clase medida.
    Sin «tools» declarado → structured (nunca nativas a quien no las tiene); si no, el `modo` de la clase del banco; si no hay, native."""
    caps = (ficha or {}).get("capacidades")
    if isinstance(caps, list) and caps and "tools" not in caps:
        return "structured", "el runtime no declara «tools»: herramientas vía JSON estructurado (como el harness)"
    c = (bloque or {}).get("clase") or {}
    if c.get("modo") in ("native", "structured"):
        return c["modo"], f"modo de la clase medida ({c.get('origen') or 'banco'})"
    return "native", "sin clase medida: native"


def anotar_modo_suites(resultados: list[dict], reg: dict, motivo: str) -> None:
    """Deja en cada resultado el modo con el que se midió (y la caída a structured si el runtime rechazó las nativas)."""
    for r in resultados:
        sub = r.setdefault("submetricas", {})
        sub["tool_mode"] = reg.get("tool_mode")
        if reg.get("caida"):
            sub["tool_mode_caida"] = reg["caida"]
        if r.get("estado") == "ok":
            r.setdefault("avisos", []).append(f"Herramientas en modo {reg.get('tool_mode')} ({motivo}"
                                              + ("; el runtime rechazó las nativas y se siguió con JSON estructurado" if reg.get("caida") else "")
                                              + ").")


def _con_topes(entradas: list[dict], modelo: str, ficha: dict, directorio: Path, conc: int) -> list[dict]:
    """Rápido: tope de pared de SEGURIDAD por benchmark = 2,5× su estimación para este modelo (mínimo 60 s): una respuesta desbocada
    no se come el modo. Las muestras no se recortan en una ejecución normal; si salta, queda en `avisos` y `omitidos_por_tope`."""
    from eval.std import registry as R
    tel = telemetria(modelo, directorio)
    f, _ = factor_modelo(modelo, ficha, tel)
    vel = velocidad_concurrente(conc)
    est = {}
    for e in entradas:
        b = R.REGISTRO[e["id"]]
        n = e["n"] if e["n"] is not None else N_TOTAL.get(e["id"], 100)
        est[e["id"]] = n * (tel["seg_item"].get(e["id"]) or float(e.get("seg") or b.seg_por_item) * f) / vel
    out = []
    for e in entradas:
        e = json.loads(json.dumps(e))
        e.pop("seg", None)
        e.setdefault("opciones", {})["tope_s"] = max(60.0, round(2.5 * est[e["id"]]))
        out.append(e)
    return out


def _con_nivel(fabrica: Callable[[str], Callable], nivel: str) -> Callable[[str], Callable]:
    """Razonamiento EXPLÍCITO en todas las peticiones (también las de las suites propias, que no pasan `think_level`): así ni el
    entorno ni la recomendación aplicada al perfil del modelo cambian lo que se mide."""
    def f(m):
        chat = fabrica(m)

        async def con(msgs, opts):
            return await chat(msgs, {**(opts or {}), "think_level": (opts or {}).get("think_level") or nivel})
        return con
    return f


async def _maybe(x):
    if asyncio.iscoroutine(x):
        return await x
    return x


# ── informe ──────────────────────────────────────────────────────────────────────────────────────────────────────────
def construir_informe(res: dict, estimacion: dict | None = None) -> tuple[dict, str]:
    from eval import scorecard as SC
    entrada = {"perfil": res.get("perfil"), "hardware": res.get("hardware"),
               "modelos": {m: {"ficha": b.get("ficha") or {}, "benchmarks": b.get("benchmarks") or {}}
                           for m, b in (res.get("modelos") or {}).items() if b.get("estado") != "no_instalado"}}
    sc = SC.construir([entrada], [res.get("harness_multi") or ""])
    L = [f"# Evaluación de modelos · {res.get('titulo')} · {res.get('fecha')}", "",
         f"Proveedor: {res.get('proveedor')} · plan `{res.get('plan_sha')}` · banco de Andromeda: `{res.get('harness_multi')}`"
         + (" · **SIMULADO: no mide modelos**" if res.get("proveedor") != "ollama" else ""), ""]
    if res.get("modo") == "rapido":
        L += ["Rápido: muestras fijas pequeñas, razonamiento APAGADO, MMLU-Pro 0-shot CoT corto (no idéntico al oficial 5-shot). "
              "IC 95 % en cada cifra: con n≈40–60 son de ±10–15 puntos; para comparar con lo publicado, usa Completo.", ""]
    L += ["## Clase, duración y razonamiento por modelo", "", "| modelo | estado | clase | duración | razonamiento | simulador τ² |",
          "|---|---|---|---|---|---|"]
    for m, b in (res.get("modelos") or {}).items():
        c = b.get("clase") or {}
        th = b.get("think") or {}
        th_txt = ("no medido" if not th else th.get("motivo") if not th.get("medido") else
                  ", ".join(f"{t}: {x['decision']}" for t, x in (th.get("por_tarea") or {}).items()) or "sin pares comparables")
        sim = (b.get("tau2_simulador") or {})
        L.append(f"| {m} | {b.get('estado')}{' (caché)' if b.get('de_cache') else ''} | {c.get('clase') or '—'}"
                 f"{' (aplicada)' if b.get('clase_aplicada') else ''} | {_fmt_min((b.get('segundos') or 0) / 60) if b.get('segundos') else '—'} | "
                 f"{th_txt} | {sim.get('modelo') or ('no disponible' if sim else '—')} |")
    L.append("")
    for m, b in (res.get("modelos") or {}).items():
        th = b.get("think") or {}
        if th.get("medido"):
            L += [f"### Razonamiento · {m}", "", "| benchmark | n | sin % | con % | ganancia | coste tiempo | coste energía |",
                  "|---|---|---|---|---|---|---|"]
            for bid, v in th["por_benchmark"].items():
                L.append(f"| {bid} | {v['n']} | {v['puntos_sin']} | {v['puntos_con']} | {v['ganancia_puntos']:+.1f} | "
                         f"{v.get('coste_tiempo_x') or '—'}× | {v.get('coste_energia_x') or '—'}{'×' if v.get('coste_energia_x') else ''} |")
            L += ["", "| tipo de tarea | decisión | motivo |", "|---|---|---|"]
            L += [f"| {t} | **{x['decision']}** | {x['motivo']} |" for t, x in th["por_tarea"].items()]
            L += ["", "Aplicar al perfil del modelo (revisable en model_profiles.json → harness.think): "
                  "`python -m eval.evaluar --aplicar-think " + (res.get("_ruta") or "<este .json>") + "`", ""]
    if res.get("tau2_simulador"):
        t = res["tau2_simulador"]
        L += ["### Simulador de usuario de τ²-bench", "", f"Regla: {t['regla']}. Configurado: {t.get('configurado') or '—'}. "
              f"Ranking al empezar: {', '.join(t.get('ranking') or []) or 'ninguno adaptado'}.", ""]
    if estimacion:
        L += ["### Estimación previa vs real", "", "| modelo | estimado | real |", "|---|---|---|"]
        for m, e in estimacion.items():
            real = ((res.get("modelos") or {}).get(m) or {}).get("segundos")
            L.append(f"| {m} | ~{_fmt_min(e.get('minutos'))} | {_fmt_min(real / 60) if real else '—'} |")
        L.append("")
    L.append(SC.a_markdown(sc).replace("# Marcador de modelos locales", "## Marcador", 1))
    return sc, "\n".join(L)


def escribir_informe(res: dict, salida: Path, estimacion: dict | None = None) -> tuple[Path, Path]:
    res["_ruta"] = str(salida.relative_to(RAIZ)) if salida.is_relative_to(RAIZ) else str(salida)
    sc, md = construir_informe(res, estimacion)
    res["marcador"] = sc
    res.pop("_ruta", None)
    _guardar(salida, res)
    salida.with_suffix(".md").write_text(md, encoding="utf-8")
    return salida, salida.with_suffix(".md")


# ── dependencias reales ─────────────────────────────────────────────────────────────────────────────────────────────
def _tags(base: str) -> list[dict]:
    try:
        import httpx
        return httpx.get(f"{base}/api/tags", timeout=10, trust_env=False).json().get("models", []) or []
    except Exception:                                 # noqa: BLE001
        return []


def deps_ollama(base: str, *, num_ctx: int | None, monitor=None, perfiles: Path | None = None, log=print,
                cache_harness: Path | None = RESULTADOS / "cache", concurrencia: int | None = None) -> Deps:
    from eval import harness_multi as hm
    from eval import harness_perfiles as hp
    conc = concurrencia or hp.concurrencia_por_defecto((hm.hardware() or {}).get("ram_gb"))

    def preparar(m):
        tags = {t.get("name"): t for t in _tags(base)}
        if tags and m not in tags:
            return {"no_instalado": True}
        for otro in hm.ollama_cargados(base) or []:      # Lite: un solo LLM a la vez
            if otro != m:
                hm.ollama_liberar(base, otro)
        f = hm.ficha_modelo(base, m, tags.get(m))
        if tags.get(m, {}).get("digest"):
            f["digest"] = tags[m]["digest"]
        return f

    def fabrica(m):
        from app.inference.backend import OllamaBackend
        backs: dict = {}

        async def chat(msgs, opts):
            opts = dict(opts or {})
            npred = opts.pop("num_predict", None)
            if npred not in backs:
                op = {"temperature": 0.0}
                if num_ctx:
                    op["num_ctx"] = int(num_ctx)
                if npred:
                    op["num_predict"] = int(npred)
                backs[npred] = OllamaBackend(base, m, timeout=1800, options=op)
            return await backs[npred].chat(msgs, opts)
        return chat

    async def harness(m, *, perfil, suites, salida, think):
        clave = "ANDROMEDA_AGENT_THINK_LEVEL"
        antes = os.environ.get(clave)
        os.environ[clave] = "high" if think else "low"           # razonamiento explícito: el perfil del modelo no interviene
        try:
            return await hm.ejecutar(modelos=[m], suites=suites, reps=1, tool_modes=list(hm.TOOL_MODES), temperaturas=[None],
                                     salida=salida, proveedor="ollama", base=base, perfil=perfil, concurrencia=conc,
                                     cache_dir=None if think else cache_harness, liberar_al_final=False, num_ctx=num_ctx,
                                     monitor=monitor, log=log)
        finally:
            if antes is None:
                os.environ.pop(clave, None)
            else:
                os.environ[clave] = antes

    def lease(m, c):
        from app.inference import single_model
        return single_model.shared_model(base, m, c)

    def liberar(m):
        hm.ollama_liberar(base, m)

    return Deps(proveedor="ollama", preparar=preparar, fabrica=fabrica, harness=harness, instalados=lambda: _tags(base), lease=lease,
                liberar=liberar, perfiles=perfiles or hm.ruta_perfiles(), concurrencia=conc, base=base, monitor=monitor,
                num_ctx=num_ctx, log=log)


def deps_simulado(log=print) -> Deps:
    """--ci: proveedores SIMULADOS (validan la orquestación, NO miden modelos; nada se aplica a las fichas)."""
    from eval import harness_multi as hm

    def fabrica(m):
        from app.agent.loop import ModelReply

        async def chat(msgs, opts):
            return ModelReply(content="Respuesta simulada. Answer: 0")
        return chat

    async def harness(m, *, perfil, suites, salida, think):
        return await hm.ejecutar(modelos=[m], suites=[s for s in suites if s in ("code", "tools")], reps=1,
                                 tool_modes=list(hm.TOOL_MODES), temperaturas=[None], salida=salida, proveedor="simulado",
                                 perfil=perfil, log=log)
    return Deps(proveedor="simulado", preparar=lambda m: {"capacidades": ["completion", "tools"]}, fabrica=fabrica, harness=harness,
                log=log)


# ── CLI ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
def _modelos_instalados(base: str) -> list[str]:
    return [t["name"] for t in _tags(base) if t.get("name") and not _es_embedding(t["name"])]

# ── candidatos del catálogo (lote CATALOGO-CANDIDATOS-30NOV) ────────────────────────────────────────────────────────────
# `core/model_catalog.candidatos_eval()` = modelos nuevos «sin medir». `--candidatos` mide los que estén INSTALADOS (nunca descarga);
# `--listar-candidatos` dice cuáles faltan, si caben en este equipo (estimación del catálogo, no medida) y la orden `ollama pull`.
def _sin_latest(n: str | None) -> str:
    n = (n or "").strip().lower()
    return n[:-7] if n.endswith(":latest") else n


def candidatos_instalados(tags: list[dict]) -> tuple[list[str], list[str]]:
    """(instalados con el nombre que da Ollama, que faltan con el nombre del catálogo)."""
    from app.core.model_catalog import candidatos_eval
    inst = {_sin_latest(t.get("name")): t.get("name") for t in tags or [] if t.get("name")}
    si, no = [], []
    for c in candidatos_eval():
        k = _sin_latest(c)
        if k in inst:
            si.append(inst[k])
        else:
            no.append(c)
    return si, no


def _memoria_equipo(hw: dict | None) -> float | None:
    hw = hw or {}
    if str(hw.get("os") or "").lower() == "darwin":
        return hw.get("ram_gb")                       # memoria unificada
    return hw.get("vram_gb") or hw.get("ram_gb")


def listar_candidatos(tags: list[dict], memoria_gb: float | None, *, ollama_ok: bool = True, gama: str = "") -> str:
    """`gama` (bajo/medio/alto/extremo, core/model_gamas) filtra la lista; vacío = todas."""
    from app.core import model_gamas as G
    from app.core.model_catalog import CATALOG, enrich_model
    si, _ = candidatos_instalados(tags)
    inst = {_sin_latest(x) for x in si}
    filas, pulls = [], []
    for m in CATALOG:
        if not m.get("eval_candidato") or (gama and G.gama_de(m) != gama):
            continue
        e = enrich_model(m, user_vram=float(memoria_gb or 0))
        cabe = {"apto": "sí", "apto_justo": "justo", "no_apto": "no"}.get(e.get("fits_status"), "?")
        esta = "sí" if _sin_latest(m["name"]) in inst else ("no" if ollama_ok else "?")
        filas.append(f"  {m['name']:<26} gama {G.gama_de(m):<7} · instalado {esta:<3} · ~{e['vram_estimated_gb']:>5} GB (estimado) · "
                     f"cabe {cabe:<5} · {m.get('license')}")
        if esta != "sí" and cabe in ("sí", "justo"):
            pulls.append(f"ollama pull {m['name']}")
    cab = (f"Candidatos sin medir (memoria de referencia {memoria_gb} GB; la cifra es la ESTIMACIÓN del catálogo, no una medida):"
           if memoria_gb else "Candidatos sin medir (memoria del equipo desconocida):")
    nota = [] if ollama_ok else ["  (Ollama no responde: no sé cuáles están instalados)"]
    out = [cab, *nota, *filas]
    if pulls:
        out += ["", "Para medirlos, descárgalos A MANO (uno a uno; Andromeda no descarga nada):", *("  " + p for p in pulls)]
    return "\n".join(out)


def _fichas_rapidas(base: str, modelos: list[str]) -> dict:
    from eval import harness_multi as hm
    tags = {t.get("name"): t for t in _tags(base)}
    out = {}
    for m in modelos:
        try:
            out[m] = hm.ficha_modelo(base, m, tags.get(m))
        except Exception:                             # noqa: BLE001
            out[m] = {}
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.evaluar", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--modo", default="rapido", choices=tuple(MODOS))
    ap.add_argument("--modelos", default="", help="coma; por defecto todos los de chat instalados en Ollama")
    ap.add_argument("--candidatos", action="store_true",
                    help="medir los candidatos nuevos del catálogo («sin medir») que estén instalados (+ los de --modelos)")
    ap.add_argument("--listar-candidatos", action="store_true",
                    help="qué candidatos faltan, si caben en este equipo y la orden «ollama pull» para descargarlos a mano")
    ap.add_argument("--gama", default="", choices=("", "bajo", "medio", "alto", "extremo"),
                    help="con --listar-candidatos/--candidatos: solo los de esa gama (core/model_gamas)")
    ap.add_argument("--memoria-gb", type=float, default=0.0,
                    help="con --listar-candidatos: memoria de referencia (por defecto la de este equipo)")
    ap.add_argument("--avanzado-perfil", default="", choices=("", "rapido", "estandar", "completo"),
                    help="avanzado: perfil interno de eval.std/harness_multi en lugar de los modos")
    ap.add_argument("--estimar", action="store_true", help="tabla de duración por modelo (Rápido y Completo) y salir")
    ap.add_argument("--partes", default="", help="harness,publica,andromeda,think,externos (por defecto todas)")
    ap.add_argument("--incluir", default="", help="opcionales pesados: terminal_bench,swe_bench_verified,aime")
    ap.add_argument("--usuario-tau2", default="", help="modelo FIJO para el simulador de usuario de τ²-bench")
    ap.add_argument("--ollama", default=os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434")
    ap.add_argument("--num-ctx", type=int, default=0)
    ap.add_argument("--monitor", action="store_true", help="energía/CPU/GPU (eval.monitor)")
    ap.add_argument("--powermetrics", default="auto", choices=("auto", "no"))
    ap.add_argument("--salida", default="")
    ap.add_argument("--nuevo", action="store_true", help="no reanudar el resultado de hoy")
    ap.add_argument("--forzar", action="store_true", help="ignorar la caché por digest")
    ap.add_argument("--no-aplicar-clase", action="store_true")
    ap.add_argument("--aplicar-think", default="", nargs="?", const="__ahora__",
                    help="aplicar la recomendación de razonamiento al perfil (sin valor: al terminar; con un .json: de ese resultado)")
    ap.add_argument("--acepto-dias", action="store_true", help="necesario con --modo integro")
    ap.add_argument("--ci", action="store_true", help="proveedores simulados: prueba la orquestación, NO mide modelos")
    ap.add_argument("--permitir-remoto", action="store_true", help="NEW-88: aceptar un Ollama que NO es este equipo")
    ap.add_argument("--comparar", default="", help="ejecución ANTERIOR (.json de evaluar o de harness_multi): al terminar escribe "
                                                   "<salida>-vs-<anterior>.md con antes/después, IC 95 %% y si la diferencia es significativa")
    a = ap.parse_args(argv)
    from eval import harness_multi as hm
    base = hm.normalizar_url(a.ollama)
    if not a.ci and not hm.es_local(base) and not a.permitir_remoto:          # NEW-88: sin nube/remoto para datos locales
        print(hm.AVISO_REMOTO.format(base=base))
        return 2
    if a.aplicar_think and a.aplicar_think != "__ahora__":
        d = _leer(Path(a.aplicar_think)) or {}
        if d.get("proveedor") != "ollama":
            print("Ese resultado no es de un Ollama real: no se aplica nada.")
            return 2
        hechos = [m for m, b in (d.get("modelos") or {}).items() if (b.get("think") or {}).get("medido")]
        for m in hechos:
            b = d["modelos"][m]
            aplicar_think(hm.ruta_perfiles(), m, b["think"], digest=(b.get("ficha") or {}).get("digest"))
            print(f"  {m}: razonamiento por tarea → " + ", ".join(f"{t} {x['decision']}" for t, x in b["think"]["por_tarea"].items()))
        print("Aplicado (revisable en model_profiles.json → harness.think)." if hechos else "Ningún modelo con razonamiento medido.")
        return 0
    if a.listar_candidatos:
        tags = _tags(base)
        print(listar_candidatos(tags, a.memoria_gb or _memoria_equipo(hm.hardware()), ollama_ok=bool(tags), gama=a.gama))
        return 0
    incluir = [x for x in a.incluir.split(",") if x]
    plan = plan_modo(a.modo, avanzado_perfil=a.avanzado_perfil or None, incluir=incluir)
    modelos = [m.strip() for m in a.modelos.split(",") if m.strip()]
    if a.candidatos:
        si, no = candidatos_instalados([] if a.ci else _tags(base))
        if a.gama:                                    # CATALOGO-GAMAS-01DIC: solo la gama pedida
            from app.core import model_gamas as G
            from app.core.model_catalog import CATALOG
            de = {_sin_latest(m["name"]): G.gama_de(m) for m in CATALOG}
            si, no = [m for m in si if de.get(_sin_latest(m)) == a.gama], [m for m in no if de.get(_sin_latest(m)) == a.gama]
        modelos += [m for m in si if m not in modelos]
        if no:
            print(f"Candidatos sin instalar (no se miden; ver --listar-candidatos): {', '.join(no)}")
    elif not modelos:
        modelos = [] if a.ci else _modelos_instalados(base)
    if not modelos:
        print("No hay modelos: pasa --modelos a,b o arranca Ollama.")
        return 3
    fichas = {} if a.ci else _fichas_rapidas(base, modelos)
    from eval import harness_perfiles as hp
    conc = 1 if a.ci else hp.concurrencia_por_defecto((hm.hardware() or {}).get("ram_gb"))
    tabla, est = tabla_estimacion(modelos, fichas=fichas, concurrencia=conc, incluir=incluir)
    print(f"Estimación por modelo ({', '.join(MODOS[m]['titulo'] for m in MODOS_VISIBLES)}):\n{tabla}\n")
    if a.estimar:
        return 0
    if a.modo == "integro" and not a.acepto_dias:
        print("AVISO: «íntegro» mide los datasets ENTEROS (MMLU-Pro 12 000 preguntas…): son DÍAS por modelo. "
              "Si de verdad lo quieres, añade --acepto-dias (y piensa en --partes para hacerlo por trozos).")
        return 2
    partes = {x for x in a.partes.split(",") if x} or None
    sufijo = ("sim-" if a.ci else "") + time.strftime("%Y%m%d")
    salida = Path(a.salida) if a.salida else RESULTADOS / f"evaluacion-{plan['modo']}-{sufijo}.json"
    if a.nuevo and salida.exists():
        salida = salida.with_name(salida.stem + time.strftime("-%H%M%S") + ".json")
    mon = None
    if a.monitor and not a.ci:
        from eval.monitor import Monitor
        mon = Monitor(1.0, powermetrics=a.powermetrics).iniciar()
    deps = deps_simulado() if a.ci else deps_ollama(base, num_ctx=a.num_ctx or None, monitor=mon)
    if not a.ci and not _tags(base):
        print(f"No responde Ollama en {base}: ábrelo y vuelve a lanzar.")
        return 3
    os.environ.setdefault("ANDROMEDA_ENVIRONMENT", "test" if a.ci else os.environ.get("ANDROMEDA_ENVIRONMENT", ""))
    estm = {m: est[m].get(plan["modo"]) for m in est} if plan["modo"] in MODOS_VISIBLES else None
    eta = {m: e["minutos"] for m, e in (estm or {}).items() if e}
    try:
        res = asyncio.run(evaluar(modelos, plan, deps, salida=salida, partes=partes, usuario_tau2=a.usuario_tau2 or None,
                                  aplicar_clase=not a.no_aplicar_clase, aplicar_think_rec=a.aplicar_think == "__ahora__",
                                  cache_dir=None if a.ci else RESULTADOS / "cache", forzar=a.forzar, eta=eta))
    except ValueError as exc:
        print(str(exc))
        return 2
    finally:
        if mon is not None:
            mon.parar()
    if mon is not None:
        try:
            from eval import informe_telemetria as it
            hj = salida.with_name(res["harness_multi"])
            if hj.exists():
                d = json.loads(hj.read_text(encoding="utf-8"))
                d.setdefault("telemetria", {})["monitor"] = mon.info()
                _guardar(hj, d)
                tmd, _ = it.escribir(hj)
                print(f"Telemetría: {tmd}")
        except Exception as exc:                      # noqa: BLE001 — el informe principal no depende de esto
            print(f"(telemetría no escrita: {type(exc).__name__})")
    js, md = escribir_informe(res, salida, estm)
    print(f"\nInforme: {md}\n         {js}")
    if a.comparar:
        print(f"Evolución: {escribir_comparacion(Path(a.comparar), js)}")
    return 0


def escribir_comparacion(antes: Path, despues: Path, destino: Path | None = None) -> Path:
    """LOTE-R5-EVAL · `--comparar`: antes/después por modelo y suite (eval/comparar.py) junto al informe nuevo."""
    from eval import comparar as C
    from app.core.fsutil import atomic_write_text
    destino = destino or despues.with_name(f"{despues.stem}-vs-{antes.stem}.md")
    c = C.comparar(C.cargar(antes), C.cargar(despues))
    atomic_write_text(destino, C.a_markdown(c, f"Evolución · {antes.name} → {despues.name}"))
    return destino


if __name__ == "__main__":
    sys.exit(main())
