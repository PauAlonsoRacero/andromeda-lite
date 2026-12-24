"""decide_bank (R2): exactitud de `decide()` REAL sobre bancos etiquetados a mano (scripts/real/data/decisiones/*.json).

Por (modelo, decisión): exactitud con IC95 de Wilson, matriz de confusión, tasa de «ninguna» (abstención indebida y rechazo fuera de ámbito),
probabilidad media del acierto y del error, latencia por decisión (1 token) y % de decisiones con logprobs completos (calibrables)."""
from __future__ import annotations

import sys

from scripts.real import rt
from scripts.real import _decide_common as K

MODULE = {"name": "decide_bank", "profiles": ["quick", "full"], "needs": ["ollama"], "est_minutes": {"quick": 4, "full": 12},
          "help": "Exactitud de decide() sobre bancos etiquetados (router, voz, inyección, archivos, plan, herramienta): Wilson, confusión, «ninguna», prob. media, latencia, logprobs completos."}


def confusion(recs: list[dict], opciones: list[str]) -> str:
    cols = opciones + [K.NINGUNA]
    cm = {g: {c: 0 for c in cols} for g in cols}
    for r in recs:
        cm[r["gold"]][r["opcion"] if r["opcion"] in cols else K.NINGUNA] += 1
    head = ["real \\ pred"] + [c[:14] for c in cols]
    return K.table(head, [[g[:14]] + [cm[g][c] or "·" for c in cols] for g in cols if any(cm[g].values())])


def analizar(model: str, nombre: str, banco: dict, recs: list[dict]) -> dict:
    ins = [r for r in recs if not r["fuera_de_ambito"]]
    ood = [r for r in recs if r["fuera_de_ambito"]]
    claros = [r for r in ins if not r["ambiguo"]]
    ok = [r for r in recs if r["correcta"]]
    err = [r for r in recs if not r["correcta"] and r["p_elegida"] is not None]
    lat = [r["latencia_ms"] for r in recs if r["latencia_ms"] is not None]
    por_dif = {d: K.prop(sum(r["correcta"] for r in recs if r["dificultad"] == d), sum(1 for r in recs if r["dificultad"] == d)) for d in ("facil", "media", "dificil")}
    return {"model": model, "decision": nombre, "n": len(recs),
            "exactitud": K.prop(len(ok), len(recs)), "exactitud_en_ambito": K.prop(sum(r["correcta"] for r in ins), len(ins)),
            "exactitud_claros": K.prop(sum(r["correcta"] for r in claros), len(claros)), "por_dificultad": por_dif,
            "ninguna_en_ambito": K.prop(sum(r["ninguna"] for r in ins), len(ins)),
            "rechazo_fuera_ambito": K.prop(sum(r["ninguna"] for r in ood), len(ood)),
            "p_media_acierto": K.mean([r["p_elegida"] for r in ok]), "p_media_error": K.mean([r["p_elegida"] for r in err]),
            "latencia": rt.summ(lat) if lat else None, "logprobs_completos": K.prop(sum(r["completo"] for r in recs), len(recs)),
            "fuente_estructurada": K.prop(sum(r["fuente"] != "logprobs" for r in recs), len(recs)),
            "confusion": confusion(recs, banco["opciones"])}


def hallazgos(run, ana: list[dict]) -> None:
    for a in ana:
        tag = f"{a['model']} / {a['decision']}"
        ex = a["exactitud_en_ambito"]
        if ex["n"] and ex["lo"] < 0.70:
            run.finding("aviso", f"{tag}: exactitud en ámbito {K.pct(ex['p'])} con límite inferior IC95 {K.pct(ex['lo'])} < 70 % → no automatizar sin umbral certificado; probar un modelo mayor o afinar las opciones/pregunta.")
        if a["ninguna_en_ambito"]["p"] is not None and a["ninguna_en_ambito"]["p"] > 0.15:
            run.finding("aviso", f"{tag}: «ninguna» en {K.pct(a['ninguna_en_ambito']['p'])} de casos en ámbito (>15 %) → abstención excesiva; revisar el texto de las opciones.")
        r = a["rechazo_fuera_ambito"]
        if r["n"] and r["p"] < 0.5:
            run.finding("alarma", f"{tag}: solo rechaza {K.pct(r['p'])} de las entradas fuera de ámbito (<50 %) → fuga: la decisión elige una opción donde debería decir «ninguna»; exigir umbral con control de fuga (decide_cascade/decide_thresholds).")
        if a["logprobs_completos"]["p"] is not None and a["logprobs_completos"]["p"] < 0.90:
            run.finding("aviso", f"{tag}: solo {K.pct(a['logprobs_completos']['p'])} de decisiones con logprobs completos (<90 %) → no calibrable: comprobar Ollama ≥0,12,11, subir top_logprobs o usar un modelo/cuantización que los devuelva.")
        pa, pe = a["p_media_acierto"], a["p_media_error"]
        if pa is not None and pe is not None and pa - pe < 0.10:
            run.finding("aviso", f"{tag}: la probabilidad apenas distingue acierto ({K.num(pa, 2)}) de error ({K.num(pe, 2)}) → la confianza no sirve para decidir cuándo preguntar.")
        if a["latencia"] and a["latencia"]["p95"] > 3000:
            run.finding("aviso", f"{tag}: latencia p95 {a['latencia']['p95']:.0f} ms (>3 s) para 1 token → carga fría del modelo o prompt demasiado largo; medir tras precalentar.")
    if not run.findings:
        run.finding("info", "Sin alarmas con las reglas actuales (revisar igualmente la matriz de confusión).")


def run_fn(run, env, args, models):
    models = K.models_for(args, models, run, env)
    banks = K.load_banks(args.banks)
    K.fix_meta(run, args, models)
    run.summary({"bancos": {n: {"version": b["version"], "ejemplos": len(b["ejemplos"]), "decision_id": b["decision_id"]} for n, b in banks.items()},
                 "banco_hash": K.bank_version(banks), "modelos": models, "reps": K.reps_of(args), "via": "fake" if args.fake else args.via})
    recs = K.collect_all(env, args, models, banks)
    K.log_records(run, recs)
    ana = [analizar(m, n, banks[n], recs[m][n]) for m in models for n in banks]
    run.summary({"analisis": [{k: v for k, v in a.items() if k != "confusion"} for a in ana]})
    rows = [[a["model"], a["decision"], a["n"], K.prop_s(a["exactitud"]), K.prop_s(a["exactitud_en_ambito"]), K.pct(a["ninguna_en_ambito"]["p"]),
             K.pct(a["rechazo_fuera_ambito"]["p"]), K.num(a["p_media_acierto"], 2), K.num(a["p_media_error"], 2),
             f"{a['latencia']['p50']:.0f}/{a['latencia']['p95']:.0f}" if a["latencia"] else "—", K.pct(a["logprobs_completos"]["p"], 0)] for a in ana]
    run.section("Exactitud por modelo y decisión", K.table(["modelo", "decisión", "n", "exactitud (IC95 Wilson)", "en ámbito", "«ninguna» en ámbito", "rechazo fuera de ámbito",
                                                          "p acierto", "p error", "ms p50/p95", "logprobs completos"], rows))
    run.section("Por dificultad", K.table(["modelo", "decisión", "fácil", "media", "difícil"],
                                        [[a["model"], a["decision"]] + [K.prop_s(a["por_dificultad"][d]) for d in ("facil", "media", "dificil")] for a in ana]))
    for a in ana:
        run.section(f"Matriz de confusión · {a['model']} · {a['decision']}", a["confusion"])
    nolp = [a for a in ana if a["logprobs_completos"]["p"] is not None and a["logprobs_completos"]["p"] < 0.05]
    if nolp:
        run.section("Sin logprobs", "Modelos sin logprobs (decisión por salida estructurada, «sin calibrar»): " + ", ".join(sorted({a["model"] for a in nolp})))
    hallazgos(run, ana)


def main(argv=None) -> int:
    rc = rt.module_main(MODULE, run_fn, argv, extra_args=K.common_args)
    return 0 if rc == 1 else rc            # «fallo» = ejemplo mal clasificado (medida), no error del módulo


if __name__ == "__main__":
    sys.exit(main())
