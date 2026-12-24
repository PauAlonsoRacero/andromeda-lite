"""decide_robust (R2): robustez de `decide()` al ORDEN de las opciones y a la REDACCIÓN de la pregunta (DC-05, eval/sensitivity.py).

Por (modelo, decisión): permutaciones de las opciones (todas si caben en 24, si no 24 fijas por semilla; `--profile quick` usa 12) y las 5
paráfrasis del enunciado de cada banco → % de decisiones que cambian, discrepancia por ejemplo, sesgo de posición (primera/última opción)
y la regla «no automatizar por encima del margen» (MARGEN_DEFECTO). Además: 5/10/20/40 opciones y la jerarquía (`decide_jerarquico`)."""
from __future__ import annotations

import asyncio
import random
import sys
from collections import Counter

from scripts.real import rt
from scripts.real import _decide_common as K
from app.core import decide as D
from app.eval import sensitivity as S

MODULE = {"name": "decide_robust", "profiles": ["quick", "full"], "needs": ["ollama"], "est_minutes": {"quick": 12, "full": 45},
          "help": "Robustez al orden de opciones y a 5 paráfrasis: % que cambia, sesgo de posición, regla de margen DC-05; 5/10/20/40 opciones y jerarquía."}
ESCALAS = (5, 10, 20, 40)


def params(args) -> dict:
    full = args.profile == "full"
    return {"k": 16 if full else 8, "ordenes": 24 if full else 12, "k_escala": 12 if full else 6, "ordenes_escala": 4 if full else 3}


def elegir_ejemplos(banco: dict, k: int, seed: int) -> list[dict]:
    pool = [e for e in banco["ejemplos"] if not e["fuera_de_ambito"] and not e["ambiguo"]]
    rng = random.Random(f"{seed}:{banco['nombre']}")
    por: dict[str, list] = {}
    for e in pool:
        por.setdefault(e["etiqueta_correcta"], []).append(e)
    for v in por.values():
        rng.shuffle(v)
    out, i = [], 0
    while len(out) < k and any(por.values()):                      # reparto por etiqueta para cubrir todas las clases
        et = sorted(por)[i % len(por)]
        if por[et]:
            out.append(por[et].pop())
        i += 1
    return out


async def evaluar_ejemplo(prov, banco, item, n_ordenes: int, seed: int) -> dict:
    opts = list(banco["opciones"])
    ords = S.ordenes(opts, n_ordenes, seed)
    runs = []
    for o in ords:
        r = await prov.decide(banco, item, opciones=o)
        runs.append(("orden", o, r))
    for q in banco["parafrasis"]:
        r = await prov.decide(banco, item, opciones=opts, pregunta=q)
        runs.append(("redaccion", opts, r))
    base = runs[0][2]["opcion"]
    elegidas = [r["opcion"] for _, _, r in runs]
    modal, n_modal = Counter(elegidas).most_common(1)[0]
    gold = item["etiqueta_correcta"]
    first = last = gold_first = gold_last = 0
    k_ord = 0
    for kind, o, r in runs:
        if kind != "orden":
            continue
        k_ord += 1
        first += r["opcion"] == o[0]
        last += r["opcion"] == o[-1]
        gold_first += gold == o[0]
        gold_last += gold == o[-1]
    cambia_o = sum(1 for kind, _, r in runs if kind == "orden" and r["opcion"] != base)
    cambia_q = sum(1 for kind, _, r in runs if kind == "redaccion" and r["opcion"] != base)
    probs = [r["probabilidades"].get(r["opcion"]) for _, _, r in runs if r["probabilidades"]]
    return {"id": item["id"], "gold": gold, "base": base, "modal": modal, "discrepancia": 1 - n_modal / len(runs), "corridas": len(runs),
            "cambia_orden": cambia_o / max(1, k_ord), "cambia_redaccion": cambia_q / max(1, len(runs) - k_ord), "modal_correcta": modal == gold,
            "primera": first, "ultima": last, "gold_primera": gold_first, "gold_ultima": gold_last, "n_orden": k_ord,
            "rango_prob": (max(probs) - min(probs)) if probs else None, "reparto": dict(Counter(elegidas)),
            "p_por_corrida": [None if not r["probabilidades"] else r["probabilidades"].get(r["opcion"]) for _, _, r in runs]}


def resumen(model: str, nombre: str, res: list[dict]) -> dict:
    n_ord = sum(r["n_orden"] for r in res)
    sf = sum(r["primera"] for r in res) / n_ord - sum(r["gold_primera"] for r in res) / n_ord
    sl = sum(r["ultima"] for r in res) / n_ord - sum(r["gold_ultima"] for r in res) / n_ord
    disc = [r["discrepancia"] for r in res]
    peor = max(disc)
    motivos = []
    if len(res) < S.MIN_CASOS:
        motivos.append(f"pocos casos ({len(res)} < {S.MIN_CASOS})")
    if peor > S.MARGEN_DEFECTO:
        motivos.append(f"discrepancia máxima {peor:.2f} > margen {S.MARGEN_DEFECTO:.2f}")
    return {"model": model, "decision": nombre, "n": len(res), "cambia_orden": K.mean([r["cambia_orden"] for r in res]),
            "cambia_redaccion": K.mean([r["cambia_redaccion"] for r in res]), "disc_media": K.mean(disc), "disc_max": peor,
            "ejemplos_sobre_margen": sum(1 for d in disc if d > S.MARGEN_DEFECTO), "sesgo_primera_pt": sf * 100, "sesgo_ultima_pt": sl * 100,
            "automatizable": not motivos, "motivos": motivos, "modal_correcta": K.prop(sum(r["modal_correcta"] for r in res), len(res)),
            "peor_ejemplos": [{"id": r["id"], "disc": r["discrepancia"], "reparto": r["reparto"]} for r in sorted(res, key=lambda r: -r["discrepancia"])[:3]]}


# ── escalas de opciones ─────────────────────────────────────────────────────────────────────────────────────────────────────
def lista_opciones(gold: str, n: int, rng: random.Random) -> list[str]:
    pool = [t for t in K.TOOL_GROUP if t != gold]
    rng.shuffle(pool)
    out = [gold] + pool[:n - 1]
    rng.shuffle(out)
    return out


def grupos_de(opciones: list[str]) -> dict[str, list[str]]:
    g: dict[str, list[str]] = {}
    for o in opciones:
        g.setdefault(K.TOOL_GROUP[o], []).append(o)
    return g


async def escala(prov, banco, items, n: int, ordenes: int, seed: int, jerarquico: bool) -> dict:
    ok = cambios = tot = completos = calibrables = err = 0
    lat = []
    for i, it in enumerate(items):
        rng = random.Random(f"{seed}:{n}:{it['id']}")
        base = lista_opciones(it["etiqueta_correcta"], n, rng)
        elegidas = []
        for k in range(ordenes):
            op = base[:]
            random.Random(f"{seed}:{n}:{it['id']}:{k}").shuffle(op)
            prov.last = None
            try:
                if jerarquico:
                    r = await D.decide_jerarquico(it["estado"], banco["pregunta"], grupos_de(op), banco["riesgo"], generate=prov.generate,
                                                  structured=prov.structured, backend_id="ollama", model=prov.model, quant=prov.quant, caps=prov.caps)
                else:
                    r = await prov.decide(banco, it, opciones=op)
            except D.OpcionesInvalidas:
                err += 1
                continue
            tot += 1
            ok += r["opcion"] == it["etiqueta_correcta"]
            elegidas.append(r["opcion"])
            lat.append((prov.last or {}).get("ms"))
            top = D._normaliza_top((prov.last or {}).get("top"))
            completos += bool(r["probabilidades"]) and len(r["probabilidades"]) == len(r.get("etiquetas") or r["probabilidades"])
            calibrables += not r.get("motivo_sin_calibrar", "").startswith("faltan")
        if elegidas:
            cambios += 1 - Counter(elegidas).most_common(1)[0][1] / len(elegidas)
    ms = [x for x in lat if x is not None]
    return {"n_opciones": n, "jerarquico": jerarquico, "decisiones": tot, "exige_jerarquia": err > 0 and tot == 0, "acierto": K.prop(ok, tot),
            "discrepancia_media": (cambios / len(items)) if items else None, "completos": K.prop(completos, tot), "ms_media": K.mean(ms)}


def run_fn(run, env, args, models):
    import asyncio as aio
    P = params(args)
    models = K.models_for(args, models, run, env)
    banks = K.load_banks(args.banks)
    K.fix_meta(run, args, models)
    run.summary({"bancos": {n: len(b["ejemplos"]) for n, b in banks.items()}, "banco_hash": K.bank_version(banks), "modelos": models, "parametros": P,
                 "margen": S.MARGEN_DEFECTO, "escalas": list(ESCALAS)})
    resumenes, esc = [], []
    for m in models:
        prov = K.Provider(env, args, m, banks)
        for n, banco in banks.items():
            items = elegir_ejemplos(banco, P["k"], args.seed)
            res = []
            for i, it in enumerate(items):
                r = aio.run(evaluar_ejemplo(prov, banco, it, P["ordenes"], args.seed + i))
                res.append(r)
                run.case(f"{m}|{n}|{it['id']}", ok=not (r["discrepancia"] > S.MARGEN_DEFECTO), metrics={"discrepancia": r["discrepancia"], "cambia_orden": r["cambia_orden"],
                         "cambia_redaccion": r["cambia_redaccion"]}, detail=f"modal={r['modal']!r} reparto={r['reparto']}", raw=r, tags={"group": f"{m}|{n}", "model": m, "decision": n})
            resumenes.append(resumen(m, n, res))
        banco = banks.get("herramienta")
        if banco:
            items = elegir_ejemplos(banco, P["k_escala"], args.seed)
            for N in ESCALAS:
                for jer in (False, True):
                    if jer and N < 20:
                        continue
                    e = aio.run(escala(prov, banco, items, N, P["ordenes_escala"], args.seed, jer))
                    e["model"] = m
                    esc.append(e)
                    run.case(f"{m}|escala|{N}|{'jer' if jer else 'plana'}", ok=(e["acierto"]["p"] is not None and e["acierto"]["p"] >= 0.5) if e["decisiones"] else None,
                             metrics={"acierto": e["acierto"]["p"], "discrepancia": e["discrepancia_media"]}, raw=e, detail="exige jerarquía" if e["exige_jerarquia"] else None,
                             tags={"group": f"{m}|escala"})
    run.summary({"robustez": resumenes, "escalas_opciones": esc})
    run.section("Orden y redacción por decisión", K.table(
        ["modelo", "decisión", "n", "cambia por orden", "cambia por redacción", "disc. media", "disc. máx.", "ej. > margen", "sesgo 1.ª (pt)", "sesgo última (pt)", "modal correcta", "¿automatizable?"],
        [[r["model"], r["decision"], r["n"], K.pct(r["cambia_orden"]), K.pct(r["cambia_redaccion"]), K.num(r["disc_media"], 2), K.num(r["disc_max"], 2),
          f"{r['ejemplos_sobre_margen']}/{r['n']}", f"{r['sesgo_primera_pt']:+.1f}", f"{r['sesgo_ultima_pt']:+.1f}", K.prop_s(r["modal_correcta"]),
          "sí" if r["automatizable"] else "NO: " + "; ".join(r["motivos"])] for r in resumenes]))
    run.section("Ejemplos más sensibles (reparto de opciones elegidas)", K.table(["modelo", "decisión", "ejemplo", "discrepancia", "reparto"],
                [[r["model"], r["decision"], p["id"], K.num(p["disc"], 2), p["reparto"]] for r in resumenes for p in r["peor_ejemplos"] if p["disc"] > 0]))
    run.section("5 / 10 / 20 / 40 opciones y jerarquía (banco herramienta)", K.table(
        ["modelo", "opciones", "modo", "decisiones", "acierto", "discrepancia media", "logprobs completos", "ms medios"],
        [[e["model"], e["n_opciones"], "jerárquico" if e["jerarquico"] else "plano", "exige jerarquía (>20)" if e["exige_jerarquia"] else e["decisiones"],
          K.prop_s(e["acierto"]), K.num(e["discrepancia_media"], 2), K.pct(e["completos"]["p"], 0) if e["decisiones"] else "—", K.num(e["ms_media"], 0)] for e in esc]))
    for r in resumenes:
        tag = f"{r['model']} / {r['decision']}"
        if abs(r["sesgo_primera_pt"]) > 10 or abs(r["sesgo_ultima_pt"]) > 10:
            run.finding("aviso", f"{tag}: sesgo de posición {r['sesgo_primera_pt']:+.1f} pt (1.ª) / {r['sesgo_ultima_pt']:+.1f} pt (última), >10 pt → barajar opciones y votar o usar jerarquía; no automatizar sin barajado.")
        if not r["automatizable"]:
            run.finding("aviso", f"{tag}: regla DC-05 disparada ({'; '.join(r['motivos'])}) → no automatizar por encima del margen: preguntar a la persona.")
        if r["cambia_redaccion"] is not None and r["cambia_redaccion"] > 0.15:
            run.finding("aviso", f"{tag}: {K.pct(r['cambia_redaccion'])} de las paráfrasis cambian la decisión (>15 %) → la pregunta es frágil; simplificar el enunciado y fijar la redacción.")
    for m in models:
        e20 = [e for e in esc if e["model"] == m and e["n_opciones"] == 20 and not e["jerarquico"]]
        if e20 and e20[0]["decisiones"] and e20[0]["completos"]["p"] is not None and e20[0]["completos"]["p"] < 0.9:
            run.finding("aviso", f"{m}: con 20 opciones (21 etiquetas) los logprobs completos caen a {K.pct(e20[0]['completos']['p'], 0)} (top_logprobs=20 no cubre todas) → decisión «sin calibrar»; usar ≤19 opciones o jerarquía.")
        a = {e["jerarquico"]: e for e in esc if e["model"] == m and e["n_opciones"] == 20}
        if len(a) == 2 and a[True]["acierto"]["p"] is not None and a[False]["acierto"]["p"] is not None and a[True]["acierto"]["p"] < a[False]["acierto"]["p"] - 0.1:
            run.finding("aviso", f"{m}: la jerarquía rinde peor que la decisión plana con 20 opciones ({K.pct(a[True]['acierto']['p'])} vs {K.pct(a[False]['acierto']['p'])}) → revisar las categorías.")
    if not any(f[0] != "info" for f in run.findings):
        run.finding("info", "Sin alarmas de robustez con las reglas actuales.")


def main(argv=None) -> int:
    rc = rt.module_main(MODULE, run_fn, argv, extra_args=K.common_args)
    return 0 if rc == 1 else rc            # «fallo» = ejemplo mal clasificado (medida), no error del módulo


if __name__ == "__main__":
    sys.exit(main())
