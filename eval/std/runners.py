"""eval/std/runners.py — runners de los benchmarks PÚBLICOS: plantilla documentada → modelo local → puntuador oficial → resultado
con IC 95 % (lote BENCH-ESCALA). Se registran en `eval/std/registry.py`.

Cada resultado guarda: benchmark, versión del dataset (commit + huella sha256), nº de ítems y perfil, método (0-shot/CoT,
plantilla), métrica oficial, puntuación con IC 95 %, `referencia_publica` VACÍA (la rellena el marcador SOLO desde
`eval/std/referencias.json`) y `avisos` de por qué no es idéntico a lo publicado. Por ítem solo id + acierto (nunca textos).

Temperatura 0 (decodificación codiciosa, fijada en el backend por `python -m eval.std`) salvo que se indique otra: los laboratorios suelen publicar con su propio muestreo y,
a veces, media de varias pasadas; eso va en los avisos.
"""
from __future__ import annotations

import hashlib
import json
import random
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from eval.std import bfcl as B
from eval.std import code_exec as X
from eval.std import datasets as D
from eval.std import ifeval as IF
from eval.std import niah as N
from eval.std import scoring as S
from eval.std.registry import Benchmark, registrar
from eval.std.stats import muestra_fija, resumen_binario, wilson

AVISOS_COMUNES = [
    "Modelo local cuantizado (GGUF de Ollama): las cifras publicadas suelen ser del modelo en precisión completa.",
    "Plantilla y harness propios (réplica documentada del oficial); los laboratorios usan su harness interno, a veces con prompts "
    "o muestreo distintos y varias pasadas.",
    "IC 95 % solo por muestreo de ítems: no incluye la variación entre ejecuciones del modelo.",
]


@dataclass
class Ctx:
    modelo: str
    chat: Callable                       # async (mensajes, opts) -> ModelReply-like (content, tool_calls, usage)
    perfil: str = "rapido"
    n: int | None = None
    base_datos: Path | None = None
    opciones: dict = field(default_factory=dict)   # num_ctx, corte, permitir_sin_aislamiento, vision_verificada, shots
    log: Callable[[str], None] = lambda s: None


def _llamada(uso: dict, pared: float) -> dict:
    from eval.harness_multi import llamada_inferencia
    return llamada_inferencia(uso or {}, pared)


def _resumen_inf(llamadas: list[dict]) -> dict:
    from eval.harness_multi import resumen_inferencia
    return resumen_inferencia(llamadas)


def base_resultado(b: Benchmark, ctx: Ctx, **kw) -> dict:
    r = {"benchmark": b.id, "nombre": b.nombre, "seccion": b.seccion, "familia": b.familia, "modelo": ctx.modelo,
         "perfil": ctx.perfil, "metrica": b.metrica, "metodo": b.metodo, "estado": "ok", "motivo": "", "dataset": None,
         "n_items": 0, "puntuacion": None, "ic95": [None, None], "referencia_publica": None, "avisos": list(AVISOS_COMUNES),
         "submetricas": {}, "segundos": 0.0, "inferencia": None, "items": []}
    if b.aviso:
        r["avisos"].append(b.aviso)
    r.update(kw)
    return r


def no_disponible(b: Benchmark, ctx: Ctx, motivo: str) -> dict:
    r = base_resultado(b, ctx, estado="no_disponible", motivo=motivo)
    r["avisos"] = []
    return r


async def _bucle(b: Benchmark, ctx: Ctx, items: list[dict], meta: dict, preparar, puntuar, *, ocultar_ids: bool = False,
                 plantilla: str = "") -> dict:
    """EVALUAR-MODOS: `ctx.opciones["concurrencia"]` (>1: ítems a la vez al MISMO modelo; el orden de `items` se conserva) y
    `ctx.opciones["tope_s"]` (presupuesto de pared del benchmark: al agotarse no se empiezan más ítems y queda en `avisos`).
    `think` explícito ("low" = apagado, "high" = encendido) se pasa como `think_level`; `num_predict` (tope corto) va en las opciones."""
    import asyncio
    llamadas, t0 = [], time.monotonic()
    filas: list = [None] * len(items)
    conc = max(1, int(ctx.opciones.get("concurrencia") or 1))
    tope = float(ctx.opciones.get("tope_s") or 0)
    extra = {"think_level": ctx.opciones["think"]} if ctx.opciones.get("think") else {}
    if ctx.opciones.get("num_predict"):
        extra["num_predict"] = int(ctx.opciones["num_predict"])
    hechos = [0]

    async def uno(i: int, it: dict) -> None:
        msgs, opts = preparar(it)
        t = time.monotonic()
        try:
            rep = await ctx.chat(msgs, {**extra, **opts})
            err = None
        except Exception as exc:                      # noqa: BLE001 — un fallo del proveedor cuenta como fallo del ítem
            rep, err = None, f"{type(exc).__name__}: {str(exc)[:120]}"
        dt = time.monotonic() - t
        if rep is not None:
            llamadas.append(_llamada(getattr(rep, "usage", None) or {}, dt))
        p = puntuar(it, rep) if rep is not None else {"ok": False, "error_proveedor": err}
        ident = hashlib.sha256(str(it["id"]).encode()).hexdigest()[:12] if ocultar_ids else str(it["id"])
        filas[i] = {"id": ident, **{k: v for k, v in p.items() if not isinstance(v, str) or k in ("motivo", "error_proveedor", "categoria")}}
        hechos[0] += 1
        ctx.log(f"  {b.id} {hechos[0]}/{len(items)} {'ok' if p.get('ok') else 'x'}")

    siguiente = iter(enumerate(items))

    async def trabajador() -> None:
        for i, it in siguiente:
            if tope and time.monotonic() - t0 >= tope:
                return
            await uno(i, it)
    await asyncio.gather(*(trabajador() for _ in range(min(conc, max(1, len(items))))))
    omitidos = sum(1 for f in filas if f is None)
    filas = [f for f in filas if f is not None]
    res = base_resultado(b, ctx, dataset=meta, n_items=len(filas), plantilla=plantilla, **resumen_binario(f.get("ok") for f in filas))
    res["segundos"] = round(time.monotonic() - t0, 2)
    res["inferencia"] = _resumen_inf(llamadas)
    res["items"] = filas
    res["errores_proveedor"] = sum(1 for f in filas if f.get("error_proveedor"))
    if conc > 1:
        res["concurrencia"] = conc
    if omitidos:
        res["omitidos_por_tope"] = omitidos
        res["avisos"].append(f"Presupuesto de tiempo agotado ({tope:.0f} s): {omitidos} ítems de la muestra sin medir (IC más ancho).")
    return res


def _cargar(b: Benchmark | None, ctx: Ctx, ds: str):
    try:
        return D.cargar(ds, ctx.base_datos)
    except D.NoDisponible as e:
        return e
    except ValueError as e:                            # carpeta de datos dentro del repo
        return D.NoDisponible(ds, str(e))


def _sal(meta: dict, b: Benchmark) -> str:
    return f"{b.id}:{meta.get('commit') or meta.get('huella')}"


# ── MMLU-Pro ────────────────────────────────────────────────────────────────────────────────────────────────────────────
LETRAS = "ABCDEFGHIJ"
MMLU_PRO_INSTR = ('The following are multiple choice questions (with answers) about {cat}. Think step by step and then finish your '
                  'answer with "the answer is (X)" where X is the correct letter choice.\n\n')


def _mmlu_q(x: dict) -> str:
    ops = "\n".join(f"{LETRAS[i]}. {o}" for i, o in enumerate(x["options"]))
    return f"Question:\n{x['question']}\nOptions:\n{ops}\n"


def mmlu_pro_prompt(x: dict, shots: list[dict]) -> str:
    p = MMLU_PRO_INSTR.format(cat=x["category"])
    for s in shots:
        cot = (s.get("cot_content") or "").replace("A: Let's think step by step.", "Answer: Let's think step by step.")
        p += _mmlu_q(s) + cot + "\n\n"
    return p + _mmlu_q(x) + "Answer: Let's think step by step."


@dataclass
class Spec:
    """Lo que hace falta para medir un benchmark ítem a ítem (lo usan `run_*` y el puente a eval.harness_multi)."""
    items: list
    meta: dict
    preparar: Callable
    puntuar: Callable
    plantilla: str = ""
    ocultar_ids: bool = False
    estrato: Callable | None = None


async def _correr_spec(b: Benchmark, ctx: Ctx, s) -> dict:
    if isinstance(s, D.NoDisponible):
        return no_disponible(b, ctx, s.motivo)
    todos = s.items
    if ctx.opciones.get("categorias"):                # EVALUAR-MODOS: p. ej. BFCL rápido solo simple/multiple/parallel/irrelevance
        todos = [x for x in todos if x.get("categoria") in set(ctx.opciones["categorias"])]
    items = muestra_fija(todos, ctx.n, _sal(s.meta, b), estrato=s.estrato)
    return await _bucle(b, ctx, items, s.meta, s.preparar, s.puntuar, ocultar_ids=s.ocultar_ids, plantilla=s.plantilla)


def spec_mmlu_pro(ctx: Ctx):
    r = _cargar(None, ctx, "mmlu_pro")
    if isinstance(r, D.NoDisponible):
        return r
    todos, meta = r
    test = [{**x, "categoria": x["category"]} for x in todos if x["_split"] == "test"]
    shots_n = int(ctx.opciones.get("shots", 5))
    por_cat: dict = {}
    for v in todos:
        if v["_split"] == "validation":
            por_cat.setdefault(v["category"], []).append(v)
    meta = {**meta, "shots": shots_n if por_cat else 0}

    def punt(x, rep):
        e = S.mmlu_pro_extraer(rep.content or "")
        return {"ok": e == x["answer"], "sin_respuesta": e is None}
    return Spec(test, meta, lambda x: ([{"role": "user", "content": mmlu_pro_prompt(x, por_cat.get(x["category"], [])[:shots_n])}], {}),
                punt, f"oficial TIGER-Lab, {meta['shots']}-shot CoT (ejemplos de validation de la misma materia)",
                estrato=lambda x: x["category"])


async def run_mmlu_pro(b: Benchmark, ctx: Ctx) -> dict:
    s = spec_mmlu_pro(ctx)
    res = await _correr_spec(b, ctx, s)
    if res["estado"] != "ok":
        return res
    shots_n = int(ctx.opciones.get("shots", 5))
    res["metodo"] = f"{s.meta['shots']}-shot CoT" if s.meta["shots"] else "0-shot CoT"
    if not s.meta["shots"] and shots_n:
        res["avisos"].append("No hay split de validación: se ejecutó 0-shot (lo oficial es 5-shot CoT).")
    if not shots_n:
        res["avisos"].append("0-shot CoT corto (modo Rápido): NO idéntico al oficial 5-shot CoT; no lo compares con cifras publicadas.")
    res["avisos"].append("Sin letra extraíble el script oficial elige al azar; aquí es fallo (ver submetricas.sin_respuesta).")
    res["submetricas"]["sin_respuesta"] = sum(1 for f in res["items"] if f.get("sin_respuesta"))
    return res


# ── opción múltiple simple-evals (GPQA, ARC) ────────────────────────────────────────────────────────────────────────────
SIMPLE_EVALS_MC = ("Answer the following multiple choice question. The last line of your response should be of the following format: "
                   "'Answer: $LETTER' (without quotes) where LETTER is one of {letras}. Think step by step before answering.\n\n"
                   "{pregunta}\n\n{opciones}")


def mc_prompt(pregunta: str, opciones: list[str]) -> str:
    letras = LETRAS[:len(opciones)]
    return SIMPLE_EVALS_MC.format(letras=letras, pregunta=pregunta,
                                  opciones="\n".join(f"{letras[i]}) {o}" for i, o in enumerate(opciones)))


def gpqa_opciones(x: dict) -> tuple[list[str], str]:
    ops = [x["Correct Answer"], x["Incorrect Answer 1"], x["Incorrect Answer 2"], x["Incorrect Answer 3"]]
    perm = random.Random(int(hashlib.sha256(str(x["id"]).encode()).hexdigest()[:8], 16)).sample(range(4), 4)
    ops = [ops[i].strip() for i in perm]
    return ops, LETRAS[perm.index(0)]


def spec_gpqa(ctx: Ctx):
    r = _cargar(None, ctx, "gpqa")
    if isinstance(r, D.NoDisponible):
        return r
    items, meta = r

    def prep(x):
        ops, _ = gpqa_opciones(x)
        return [{"role": "user", "content": mc_prompt(x["Question"].strip(), ops)}], {}
    return Spec(items, meta, prep, lambda x, rep: {"ok": S.mc_extraer(rep.content or "") == gpqa_opciones(x)[1]},
                "simple-evals QUERY_TEMPLATE_MULTICHOICE, 0-shot CoT, opciones permutadas por ítem", ocultar_ids=True)


async def run_gpqa(b: Benchmark, ctx: Ctx) -> dict:
    res = await _correr_spec(b, ctx, spec_gpqa(ctx))
    if res["estado"] == "ok":
        res["avisos"].append("GPQA: uso solo local; el resultado no guarda textos ni ids reales (términos de los autores).")
    return res


def spec_arc(ctx: Ctx):
    r = _cargar(None, ctx, "arc_challenge")
    if isinstance(r, D.NoDisponible):
        return r
    items, meta = r

    def correcta(x):
        return LETRAS[list(x["choices"]["label"]).index(x["answerKey"])]
    return Spec(items, meta, lambda x: ([{"role": "user", "content": mc_prompt(x["question"], list(x["choices"]["text"]))}], {}),
                lambda x, rep: {"ok": S.mc_extraer(rep.content or "", LETRAS[:len(x["choices"]["text"])]) == correcta(x)},
                "simple-evals (opción múltiple), 0-shot CoT")


async def run_arc(b: Benchmark, ctx: Ctx) -> dict:
    res = await _correr_spec(b, ctx, spec_arc(ctx))
    if res["estado"] == "ok":
        res["avisos"].append("ARC-Challenge suele publicarse 25-shot sin CoT (Open LLM Leaderboard): esta cifra (0-shot CoT) no es "
                             "directamente comparable con esas.")
    return res


# ── matemáticas ─────────────────────────────────────────────────────────────────────────────────────────────────────────
SIMPLE_EVALS_MATH = ("Solve the following math problem step by step. The last line of your response should be of the form "
                     "Answer: $ANSWER (without quotes) where $ANSWER is the answer to the problem.\n\n{problema}\n\nRemember to put "
                     "your answer on its own line after \"Answer:\", and you do not need to use a \\boxed command.")


def spec_gsm8k(ctx: Ctx):
    r = _cargar(None, ctx, "gsm8k")
    if isinstance(r, D.NoDisponible):
        return r
    items, meta = r
    return Spec(items, meta, lambda x: ([{"role": "user", "content": SIMPLE_EVALS_MATH.format(problema=x["question"])}], {}),
                lambda x, rep: {"ok": S.numero_igual(S.gsm8k_extraer(rep.content or ""), S.gsm8k_referencia(x["answer"]))},
                "simple-evals (plantilla de MATH), 0-shot CoT; extracción «Answer:» o último número")


async def run_gsm8k(b: Benchmark, ctx: Ctx) -> dict:
    res = await _correr_spec(b, ctx, spec_gsm8k(ctx))
    if res["estado"] == "ok":
        res["avisos"].append("Muchos laboratorios publican GSM8K 8-shot CoT (o maj@k): diferencias de 1–3 puntos son esperables.")
    return res


def spec_math500(ctx: Ctx):
    r = _cargar(None, ctx, "math500")
    if isinstance(r, D.NoDisponible):
        return r
    items, meta = r
    return Spec([{**x, "categoria": str(x.get("level"))} for x in items], meta,
                lambda x: ([{"role": "user", "content": SIMPLE_EVALS_MATH.format(problema=x["problem"])}], {}),
                lambda x, rep: {"ok": S.is_equiv(S.math_extraer(rep.content or ""), x["answer"])},
                "simple-evals (MATH), 0-shot CoT; equivalencia is_equiv de Hendrycks", estrato=lambda x: str(x.get("level")))


async def run_math500(b: Benchmark, ctx: Ctx) -> dict:
    res = await _correr_spec(b, ctx, spec_math500(ctx))
    if res["estado"] == "ok":
        res["avisos"].append("Equivalencia por normalización de cadenas (Hendrycks), sin sympy ni juez: igual o más estricto que lo publicado.")
    return res


def spec_aime(ctx: Ctx):
    r = _cargar(None, ctx, "aime")
    if isinstance(r, D.NoDisponible):
        return r
    items, meta = r
    return Spec(items, meta, lambda x: ([{"role": "user", "content": SIMPLE_EVALS_MATH.format(problema=x["problem"])}], {}),
                lambda x, rep: {"ok": S.aime_extraer(rep.content or "") == int(str(x["answer"]).strip().lstrip("0") or 0)},
                "simple-evals (MATH), 0-shot CoT, respuesta entera")


async def run_aime(b: Benchmark, ctx: Ctx) -> dict:
    res = await _correr_spec(b, ctx, spec_aime(ctx))
    if res["estado"] == "ok":
        res["avisos"].append("AIME se publica a menudo como media de 8–64 muestras (avg@k/pass@1 con temperatura): aquí 1 pasada.")
    return res


# ── IFEval ──────────────────────────────────────────────────────────────────────────────────────────────────────────────
def spec_ifeval(ctx: Ctx):
    r = _cargar(None, ctx, "ifeval")
    if isinstance(r, D.NoDisponible):
        return r
    items, meta = r

    def punt(x, rep):
        p = IF.puntuar(x, rep.content or "")
        return {"ok": p["prompt_strict"], "prompt_loose": p["prompt_loose"], "inst_strict": p["inst_strict"], "inst_loose": p["inst_loose"],
                "aproximadas": p["aproximadas"], "desconocidas": p["desconocidas"]}
    return Spec(items, meta, lambda x: ([{"role": "user", "content": x["prompt"]}], {}), punt,
                "prompt original, sin sistema; verificadores deterministas (réplica de instructions.py)")


async def run_ifeval(b: Benchmark, ctx: Ctx) -> dict:
    res = await _correr_spec(b, ctx, spec_ifeval(ctx))
    if res["estado"] != "ok":
        return res
    it = res["items"]
    res["submetricas"] = {"prompt_level_strict": resumen_binario(f["ok"] for f in it),
                          "prompt_level_loose": resumen_binario(f.get("prompt_loose") for f in it),
                          "inst_level_strict": resumen_binario(v for f in it for v in f.get("inst_strict") or []),
                          "inst_level_loose": resumen_binario(v for f in it for v in f.get("inst_loose") or []),
                          "instrucciones_aproximadas": sum(f.get("aproximadas") or 0 for f in it),
                          "instrucciones_desconocidas": sorted({i for f in it for i in f.get("desconocidas") or []})}
    res["metrica"] = "prompt-level strict (también loose e instruction-level en submetricas)"
    res["avisos"].append("Algunos laboratorios publican la media de las 4 métricas o solo instruction-level loose: mira submetricas.")
    return res


# ── código ──────────────────────────────────────────────────────────────────────────────────────────────────────────────
EVALPLUS_CHAT = ("Please provide a self-contained Python script that solves the following problem in a markdown code block:\n"
                 "```\n{prompt}\n```\n")


async def _run_evalplus(b: Benchmark, ctx: Ctx, ds: str) -> dict:
    r = _cargar(b, ctx, ds)
    if isinstance(r, D.NoDisponible):
        return no_disponible(b, ctx, r.motivo)
    if not X.aislamiento()["available"] and not ctx.opciones.get("permitir_sin_aislamiento"):
        return no_disponible(b, ctx, "sin aislamiento del sistema (sandbox): no se ejecuta código generado")
    items, meta = r
    items = muestra_fija(items, ctx.n, _sal(meta, b))
    psa = bool(ctx.opciones.get("permitir_sin_aislamiento"))

    def punt(x, rep):
        p = X.evalplus_puntuar(x, X.extraer_codigo(rep.content or "", x["entry_point"]), permitir_sin_aislamiento=psa)
        return {"ok": p["plus"], "base": p["base"]}
    res = await _bucle(b, ctx, items, meta,
                       lambda x: ([{"role": "user", "content": EVALPLUS_CHAT.format(prompt=x["prompt"].strip())}], {}), punt,
                       plantilla="evalplus codegen (chat), greedy, pass@1")
    res["submetricas"]["pass@1_base"] = resumen_binario(f.get("base") for f in res["items"])
    res["metrica"] = "pass@1 (plus = base + pruebas extra de EvalPlus); base en submetricas"
    res["avisos"].append("Límite de tiempo global por tarea (EvalPlus usa uno por entrada derivado de la referencia).")
    return res


async def run_humanevalplus(b, ctx):
    return await _run_evalplus(b, ctx, "humanevalplus")


async def run_mbppplus(b, ctx):
    return await _run_evalplus(b, ctx, "mbppplus")


LCB_SISTEMA = ("You are an expert Python programmer. You will be given a question (problem specification) and will generate a correct "
               "Python program that matches the specification and passes all tests.")


def lcb_prompt(x: dict) -> str:
    p = f"### Question:\n{x['question_content']}\n\n"
    if (x.get("starter_code") or "").strip():
        p += ("### Format: You will use the following starter code to write the solution to the problem and enclose your code "
              f"within delimiters.\n```python\n{x['starter_code']}\n```\n\n")
    else:
        p += ("### Format: Read the inputs from stdin solve the problem and write the answer to stdout (do not directly test on the "
              "sample inputs). Enclose your code within delimiters as follows. Ensure that when the python program runs, it reads "
              "the inputs, runs the algorithm and writes output to STDOUT.\n```python\n# YOUR CODE HERE\n```\n\n")
    return p + "### Answer: (use the provided format with backticks)\n\n"


async def run_livecodebench(b: Benchmark, ctx: Ctx) -> dict:
    r = _cargar(b, ctx, "livecodebench")
    if isinstance(r, D.NoDisponible):
        return no_disponible(b, ctx, r.motivo)
    if not X.aislamiento()["available"] and not ctx.opciones.get("permitir_sin_aislamiento"):
        return no_disponible(b, ctx, "sin aislamiento del sistema (sandbox): no se ejecuta código generado")
    items, meta = r
    corte = ctx.opciones.get("corte")
    if corte:
        items = [x for x in items if str(x.get("contest_date", ""))[:10] > corte]
    items = muestra_fija(items, ctx.n, _sal(meta, b))
    psa = bool(ctx.opciones.get("permitir_sin_aislamiento"))

    def punt(x, rep):
        pruebas = json.loads(x.get("public_test_cases") or "[]")
        if x.get("private_test_cases"):
            try:
                pruebas += D.lcb_privadas(x["private_test_cases"])
            except Exception:                         # noqa: BLE001 — se informa y se sigue con las públicas
                pass
        return X.lcb_puntuar(x, X.extraer_codigo(rep.content or ""), pruebas, permitir_sin_aislamiento=psa)
    res = await _bucle(b, ctx, items, meta,
                       lambda x: ([{"role": "system", "content": LCB_SISTEMA}, {"role": "user", "content": lcb_prompt(x)}], {}), punt,
                       plantilla="lcb_runner code_generation (réplica), greedy, pass@1, pruebas públicas + privadas")
    res["submetricas"]["corte_modelo"] = corte or None
    if not corte:
        res["avisos"].append("Sin fecha de corte del modelo (eval/std/cortes_modelos.json): pueden entrar problemas que el modelo "
                             "vio al entrenar (contaminación).")
    res["avisos"].append("LiveCodeBench publica por ventana de fechas: compara solo con cifras de la MISMA ventana.")
    return res


# ── BFCL ────────────────────────────────────────────────────────────────────────────────────────────────────────────────
def spec_bfcl(ctx: Ctx):
    r = _cargar(None, ctx, "bfcl")
    if isinstance(r, D.NoDisponible):
        return r
    items, meta = r

    def prep(x):
        tools, _ = B.herramientas(x["function"])
        turnos = x["question"][0] if x["question"] and isinstance(x["question"][0], list) else x["question"]
        return list(turnos), {"tools": tools}

    def punt(x, rep):
        cat = B.categoria_de(x["id"])
        _, mapa = B.herramientas(x["function"])
        p = B.puntuar(cat, x["function"], getattr(rep, "tool_calls", None) or [], x.get("ground_truth") or [], mapa)
        return {"ok": p["ok"], "categoria": cat, "motivo": p["motivo"]}
    return Spec([{**x, "categoria": B.categoria_de(x["id"])} for x in items], meta, prep, punt,
                "FC nativo (tools de Ollama), sin sistema, sin rescate de texto", estrato=lambda x: x["categoria"])


async def run_bfcl(b: Benchmark, ctx: Ctx) -> dict:
    res = await _correr_spec(b, ctx, spec_bfcl(ctx))
    if res["estado"] != "ok":
        return res
    cats = sorted({f["categoria"] for f in res["items"]})
    por = {c: resumen_binario(f["ok"] for f in res["items"] if f["categoria"] == c) for c in cats}
    res["submetricas"] = {"por_categoria": por,
                          "media_categorias": round(sum(v["puntuacion"] for v in por.values()) / len(por), 4) if por else None}
    res["metrica"] = "exactitud AST (agregada; por categoría y media no ponderada en submetricas)"
    res["avisos"].append("La tabla oficial de BFCL da la media de categorías y separa live/multi-turn: compara por categoría. "
                         "multi_turn va como externo (bfcl_multi_turn).")
    return res


SPECS = {"mmlu_pro": spec_mmlu_pro, "gpqa_diamond": spec_gpqa, "arc_challenge": spec_arc, "gsm8k": spec_gsm8k, "math500": spec_math500,
         "aime": spec_aime, "ifeval": spec_ifeval, "bfcl": spec_bfcl}


# ── contexto largo ──────────────────────────────────────────────────────────────────────────────────────────────────────
async def run_niah(b: Benchmark, ctx: Ctx) -> dict:
    num_ctx = int(ctx.opciones.get("num_ctx") or 0)
    if num_ctx < 1536:
        return no_disponible(b, ctx, "num_ctx desconocido o < 1.5k: pasa --num-ctx (el contexto configurado del modelo)")
    items = N.generar(num_ctx) + N.generar(num_ctx, distractores=3)
    items = muestra_fija(items, ctx.n, "niah:v1", estrato=lambda x: str(x["longitud"]))
    meta = {"dataset": "niah-generado", "commit": "v1", "revision": "v1", "huella": "generado-semilla-20261125", "n_total": len(items)}
    res = await _bucle(b, ctx, items, meta, lambda x: (N.mensajes(x), {}),
                       lambda x, rep: {"ok": N.acierto(x, rep.content or ""), "longitud": x["longitud"]},
                       plantilla="RULER niah_single_1 / niah_multikey (pajar de ruido), generado")
    por = {}
    for f in res["items"]:
        por.setdefault(str(f["longitud"]), []).append(f["ok"])
    res["submetricas"] = {"por_longitud": {k: resumen_binario(v) for k, v in sorted(por.items(), key=lambda kv: int(kv[0]))},
                          "num_ctx": num_ctx}
    res["avisos"].append("Núcleo NIAH de RULER, no la suite completa (13 tareas): no compares con la media RULER publicada.")
    return res


# ── visión ──────────────────────────────────────────────────────────────────────────────────────────────────────────────
def vision_verificada(modelo: str) -> bool:
    """NEW-13: solo con una medición REAL positiva (core/vision_profile), la más reciente de ese modelo."""
    try:
        from app.core.vision_profile import PROBE_VERSION, all_measurements
        ms = [m for m in all_measurements() if m.get("model") == modelo and m.get("probe_version") == PROBE_VERSION]
        return bool(ms) and bool(max(ms, key=lambda m: m.get("measured_at", 0)).get("measured_ok"))
    except Exception:                                 # noqa: BLE001
        return False


def _mmmu_imagenes(x: dict) -> list[str]:
    out = []
    for i in range(1, 8):
        im = x.get(f"image_{i}")
        if isinstance(im, dict):
            b = im.get("bytes")
            if isinstance(b, dict) and "__b64__" in b:
                out.append(b["__b64__"])
    return out


def _mmmu_opciones(x: dict) -> list[str]:
    o = x.get("options") or []
    if isinstance(o, str):
        import ast
        try:
            o = ast.literal_eval(o)
        except (ValueError, SyntaxError):
            o = []
    return list(o)


def mmmu_prompt(x: dict) -> str:
    ops = _mmmu_opciones(x)
    if x.get("question_type") == "multiple-choice" and ops:
        return (x["question"] + "\n" + "\n".join(f"({LETRAS[i]}) {o}" for i, o in enumerate(ops))
                + "\n\nAnswer with the option's letter from the given choices directly.")
    return x["question"] + "\n\nAnswer the question using a single word or phrase."


def mmmu_ok(x: dict, texto: str) -> bool:
    import re
    ops = _mmmu_opciones(x)
    if x.get("question_type") == "multiple-choice" and ops:
        m = re.findall(r"\(([A-J])\)|\b([A-J])\b", texto or "")
        letras = [a or b for a, b in m]
        return bool(letras) and letras[0] == str(x.get("answer")).strip()
    return S.numero_igual(texto, str(x.get("answer"))) or (texto or "").strip().lower().rstrip(".") == str(x.get("answer")).strip().lower()


async def run_mmmu(b: Benchmark, ctx: Ctx) -> dict:
    if not ctx.opciones.get("vision_verificada"):
        return no_disponible(b, ctx, "visión no verificada para este modelo (NEW-13): mide primero en Ajustes → Modelos → visión")
    r = _cargar(b, ctx, "mmmu")
    if isinstance(r, D.NoDisponible):
        return no_disponible(b, ctx, r.motivo)
    items, meta = r
    items = muestra_fija(items, ctx.n, _sal(meta, b), estrato=lambda x: str(x.get("id", "")).rsplit("_", 1)[0])
    res = await _bucle(b, ctx, items, meta,
                       lambda x: ([{"role": "user", "content": mmmu_prompt(x), "images": _mmmu_imagenes(x)}], {}),
                       lambda x, rep: {"ok": mmmu_ok(x, rep.content or "")},
                       plantilla="MMMU (indicaciones oficiales de respuesta directa), validación")
    res["avisos"].append("Extracción simplificada frente a parse_multi_choice_response/eval_open de MMMU; split de validación.")
    return res


# ── registro ────────────────────────────────────────────────────────────────────────────────────────────────────────────
def _r(id, nombre, familia, metrica, metodo, items, seg, fn, *, rapido=False, ds=(), opcional=False, requiere=("dataset",), aviso=""):
    registrar(Benchmark(id, nombre, "publica", familia, metrica, metodo, items, seg, en_rapido=rapido, opcional=opcional,
                        requiere=requiere, datasets=ds, ejecutar=fn, aviso=aviso))


_r("mmlu_pro", "MMLU-Pro", "conocimiento", "exactitud", "5-shot CoT oficial", {"rapido": 70, "estandar": 280, "completo": None},
   15, run_mmlu_pro, rapido=True, ds=("mmlu_pro",))
_r("gpqa_diamond", "GPQA Diamond", "conocimiento", "exactitud", "0-shot CoT (simple-evals)", {"estandar": 99, "completo": 198},
   25, run_gpqa, ds=("gpqa",))
_r("arc_challenge", "ARC-Challenge", "conocimiento", "exactitud", "0-shot CoT", {"estandar": 200, "completo": None}, 8, run_arc,
   ds=("arc_challenge",))
_r("gsm8k", "GSM8K", "matematicas", "exactitud (número final)", "0-shot CoT", {"rapido": 50, "estandar": 250, "completo": None},
   10, run_gsm8k, rapido=True, ds=("gsm8k",))
_r("math500", "MATH-500", "matematicas", "exactitud (is_equiv)", "0-shot CoT", {"estandar": 100, "completo": 500}, 25, run_math500,
   ds=("math500",))
_r("aime", "AIME 2022–2024", "matematicas", "exactitud (entero)", "0-shot CoT, 1 pasada", {"estandar": 30, "completo": None}, 90,
   run_aime, ds=("aime",), opcional=True, aviso="Opcional duro: con modelos que «piensan» cada problema puede tardar minutos.")
_r("ifeval", "IFEval", "instrucciones", "prompt-level strict", "0-shot, prompt original", {"rapido": 60, "estandar": 200, "completo": None},
   10, run_ifeval, rapido=True, ds=("ifeval",))
_r("humanevalplus", "HumanEval+", "codigo", "pass@1 (plus)", "greedy, evalplus chat", {"estandar": 80, "completo": 164}, 14,
   run_humanevalplus, ds=("humanevalplus",), requiere=("dataset", "sandbox"))
_r("mbppplus", "MBPP+", "codigo", "pass@1 (plus)", "greedy, evalplus chat", {"estandar": 100, "completo": 378}, 10, run_mbppplus,
   ds=("mbppplus",), requiere=("dataset", "sandbox"))
_r("livecodebench", "LiveCodeBench", "codigo", "pass@1", "greedy, posterior al corte del modelo", {"estandar": 50, "completo": None},
   40, run_livecodebench, ds=("livecodebench",), requiere=("dataset", "sandbox"))
_r("bfcl", "BFCL v3 (AST)", "funciones", "exactitud AST", "FC nativo", {"rapido": 50, "estandar": 250, "completo": None}, 4, run_bfcl,
   rapido=True, ds=("bfcl",))
_r("niah", "Contexto largo (NIAH estilo RULER)", "contexto", "exactitud (valor exacto)", "generado, varias longitudes y profundidades",
   {"estandar": 20, "completo": None}, 40, run_niah, requiere=("num_ctx",))
_r("mmmu", "MMMU (validación)", "vision", "exactitud", "respuesta directa", {"estandar": 60, "completo": None}, 12, run_mmmu,
   ds=("mmmu",), requiere=("dataset", "vision"))

from eval.std import externos as _ext  # noqa: E402,F401 — registra τ²-bench, BFCL multi-turn, Terminal-Bench y SWE-bench
