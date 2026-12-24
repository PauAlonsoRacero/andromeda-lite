"""decide_cascade (R2): cascada modelo pequeño → grande (DC-06, core/decision_guarantees.py).

Con un modelo pequeño y otro grande instalados: umbral certificado del pequeño por decisión (con control de fuga fuera de ámbito), fuga
fuera de ámbito (cota superior de Clopper-Pearson), ahorro de cómputo medido (ms y tokens estimados), acierto con y sin cascada por
segmento (decisión y dificultad) y recomendación automática de activarla por decisión. `--small/--large` fijan los modelos (def.: el más
pequeño y el más grande de los instalados)."""
from __future__ import annotations

import sys

from scripts.real import rt
from scripts.real import _decide_common as K
from app.core import decide as D
from app.core import decision_guarantees as G
from app.eval import calibration as C

MODULE = {"name": "decide_cascade", "profiles": ["quick", "full"], "needs": ["ollama", "2 modelos"], "est_minutes": {"quick": 6, "full": 20},
          "help": "Cascada pequeño→grande: umbral certificado, fuga fuera de ámbito, ahorro (ms/tokens), precisión con/sin cascada por segmento y recomendación por decisión."}
OBJETIVO, ALPHA, MARGEN_FUGA = 0.95, 0.05, 0.15


def extra(p):
    K.common_args(p)
    p.add_argument("--small", default=None, help="modelo pequeño (def.: el de menor tamaño)")
    p.add_argument("--large", default=None, help="modelo grande (def.: el de mayor tamaño)")
    p.add_argument("--objetivo", type=float, default=OBJETIVO, help="acierto objetivo del umbral (def. 0,95)")
    p.add_argument("--margen-fuga", type=float, default=MARGEN_FUGA, help="máxima fuga fuera de ámbito admitida, cota superior (def. 0,15)")
    p.add_argument("--tolerancia", type=float, default=0.02, help="pérdida de precisión tolerada por la cascada (def. 0,02)")


def elegir_modelos(args, env, models: list[str]) -> tuple[str, str]:
    if args.fake and not (args.small and args.large):
        return args.small or "fake-medio", args.large or "fake-grande"
    if args.small and args.large:
        return args.small, args.large
    tam = {t.get("name"): t.get("size") or 0 for t in env.client.tags()}
    orden = sorted(models, key=lambda m: tam.get(m, 0))
    if len(orden) < 2:
        raise rt.Omitido(f"decide_cascade necesita al menos 2 modelos de chat (pequeño y grande); hay {len(orden)} ({', '.join(orden) or 'ninguno'}). "
                         "Pasa --models a,b o `--small X --large Y`, o `ollama pull` otro modelo.")
    return args.small or orden[0], args.large or orden[-1]


def estado(model, nombre, banco, recs, args):
    labels = D.etiquetas(len(banco["opciones"]) + 1)
    ev = C.evaluar(K.muestras(recs), labels, model=model, quant=args.quant, min_cal=args.min_cal, min_test=args.min_test)
    t = ev["temperatura"] if ev["aceptada"] else 1.0
    return labels, t, ev["aceptada"]


def items_pares(small: list[dict], large: list[dict], labels_s, t_s, labels_l, t_l, part: str) -> list[dict]:
    """Items dentro de ámbito con logprobs completos en el pequeño: {conf_pequeno, correcta_pequeno, correcta_mayor, ...}."""
    by_l = {r["id"]: r for r in large}
    out = []
    for r in small:
        if r["particion"] != part or r["fuera_de_ambito"] or not r["completo"] or r["fuente"] != "logprobs":
            continue
        p, i = K.softmax_conf(r["logprobs"], labels_s, t_s)
        conf = 0.0 if labels_s[i] == labels_s[-1] else p[i]            # «ninguna» nunca se automatiza
        rl = by_l.get(r["id"])
        if rl is None:
            continue
        out.append({"id": r["id"], "conf_pequeno": conf, "correcta_pequeno": labels_s[i] == r["gold_label"], "correcta_mayor": rl["correcta"],
                    "dificultad": r["dificultad"], "ms_p": r["latencia_ms"] or 0.0, "ms_g": rl["latencia_ms"] or 0.0,
                    "tok_p": r["prompt_tokens_est"] or 0, "tok_g": rl["prompt_tokens_est"] or 0})
    return out


def confs_fuera(small: list[dict], labels, t, part: str) -> list[float]:
    out = []
    for r in small:
        if r["particion"] != part or not r["fuera_de_ambito"]:
            continue
        if not r["completo"] or r["fuente"] != "logprobs":
            out.append(0.0)                                             # sin probabilidad calibrada no se automatiza: no fuga
            continue
        p, i = K.softmax_conf(r["logprobs"], labels, t)
        out.append(0.0 if labels[i] == labels[-1] else p[i])
    return out


def run_fn(run, env, args, models):
    models = K.models_for(args, models, run, env)
    pe, gr = elegir_modelos(args, env, models)
    K.fix_meta(run, args, [pe, gr])
    banks = K.load_banks(args.banks)
    run.summary({"pequeno": pe, "grande": gr, "objetivo": args.objetivo, "alpha": ALPHA, "margen_fuga": args.margen_fuga, "tolerancia": args.tolerancia,
                 "banco_hash": K.bank_version(banks), "reps": K.reps_of(args), "costes": "ms medidos por decisión; tokens = estimación len(prompt)/4"})
    recs = K.collect_all(env, args, [pe, gr], banks)
    K.log_records(run, recs)
    filas, seg_rows, dif_rows, recomend = [], [], [], {}
    for n, banco in banks.items():
        ls, ts, acs = estado(pe, n, banco, recs[pe][n], args)
        lg, tg, acg = estado(gr, n, banco, recs[gr][n], args)
        cal = items_pares(recs[pe][n], recs[gr][n], ls, ts, lg, tg, "calibracion")
        tst = items_pares(recs[pe][n], recs[gr][n], ls, ts, lg, tg, "test")
        fuera_cal, fuera_tst = confs_fuera(recs[pe][n], ls, ts, "calibracion"), confs_fuera(recs[pe][n], ls, ts, "test")
        pares_cal = [(i["conf_pequeno"], i["correcta_pequeno"]) for i in cal if i["conf_pequeno"] > 0]
        res = G.certificar_umbral(pares_cal, objetivo=args.objetivo, alpha=ALPHA, calibrada=acs, min_calibracion=args.min_cal)
        res_fuga = G.certificar_umbral(pares_cal, objetivo=args.objetivo, alpha=ALPHA, calibrada=acs, min_calibracion=args.min_cal,
                                       muestras_fuera_ambito=fuera_cal or None, margen_fuga=args.margen_fuga if fuera_cal else None)
        ms_p = K.mean([i["ms_p"] for i in cal + tst]) or 1.0
        ms_g = K.mean([i["ms_g"] for i in cal + tst]) or 4.0
        tok_p, tok_g = K.mean([i["tok_p"] for i in cal + tst]) or 1.0, K.mean([i["tok_g"] for i in cal + tst]) or 4.0
        ev = G.evaluar_cascada(tst, res, coste_pequeno=ms_p, coste_mayor=ms_g, tolerancia=args.tolerancia, min_prueba=args.min_test)
        # fuga fuera de ámbito del pequeño a ese umbral (test) y abstención del grande solo
        if fuera_tst and res.umbral is not None:
            fugas = sum(1 for c in fuera_tst if c >= res.umbral)                       # un único umbral fijado antes: alfa sin Bonferroni
            fuga = {"n": len(fuera_tst), "fugas": fugas, "fuga": fugas / len(fuera_tst), "cota_superior": G.clopper_pearson_superior(fugas, len(fuera_tst), ALPHA)}
        else:
            fuga = {"n": len(fuera_tst), "fugas": None, "fuga": None, "cota_superior": None}
        n_fuera_necesarios = K.n_necesario(1 - args.margen_fuga, ALPHA, 0.0)            # n con 0 fugas para que la cota superior baje del margen
        ood_g = [r for r in recs[gr][n] if r["fuera_de_ambito"] and r["particion"] == "test"]
        rech_g = K.prop(sum(r["ninguna"] for r in ood_g), len(ood_g))
        ahorro_tok = None
        if res.umbral is not None and tst:
            esc = sum(1 for i in tst if i["conf_pequeno"] < res.umbral)
            ahorro_tok = 1 - (tok_p * len(tst) + tok_g * esc) / (tok_g * len(tst))
        # recomendación
        motivo = ev["razon"]
        activa = bool(ev["activa"])
        if activa and fuga["cota_superior"] is not None and fuga["cota_superior"] > args.margen_fuga:
            activa, motivo = False, (f"fuga fuera de ámbito {K.pct(fuga['cota_superior'])} (cota sup., {fuga['fugas']}/{fuga['n']}) > {K.pct(args.margen_fuga, 0)}"
                                 f"; con 0 fugas harían falta ≥{n_fuera_necesarios} ejemplos fuera de ámbito de test")
        recomend[n] = {"activar": activa, "motivo": motivo, "umbral_con_fuga_certifica": res_fuga.automatizar, "n_fuera_necesarios": n_fuera_necesarios}
        filas.append([n, K.num(res.umbral, 3) if res.umbral is not None else "—", res.razon, K.pct(res.cobertura_certificada, 0), K.pct(ev["cobertura_pequeno"], 0),
                      K.pct(ev["acierto_mayor"]), K.pct(ev["acierto_cascada"]), K.pct(ev["ahorro"]) if ev["ahorro"] is not None else "—", K.pct(1 - ahorro_tok) if ahorro_tok is not None else "—",
                      f"{ms_p:.0f}/{ms_g:.0f}", f"{fuga['fugas']}/{fuga['n']} (cota {K.pct(fuga['cota_superior'])})" if fuga["fuga"] is not None else f"—/{fuga['n']}",
                      K.pct(rech_g["p"], 0), K.num(res.auroc, 2), "ACTIVAR" if activa else f"no ({motivo})"])
        run.case(f"{n}|cascada", ok=activa, detail=motivo, raw={"umbral": res.as_dict(), "evaluacion": ev, "fuga": fuga, "n_cal": len(cal), "n_test": len(tst)},
                 metrics={"ahorro": ev["ahorro"], "cobertura_pequeno": ev["cobertura_pequeno"]}, tags={"group": "cascada"})
        # por dificultad (en test): acierto del pequeño solo, del grande solo y de la cascada con el umbral
        for d in ("facil", "media", "dificil"):
            sub = [i for i in tst if i["dificultad"] == d]
            if not sub:
                continue
            t = res.umbral
            casc = sum(1 for i in sub if (i["correcta_pequeno"] if (t is not None and i["conf_pequeno"] >= t) else i["correcta_mayor"]))
            dif_rows.append([n, d, len(sub), K.pct(sum(i["correcta_pequeno"] for i in sub) / len(sub)), K.pct(sum(i["correcta_mayor"] for i in sub) / len(sub)),
                             K.pct(casc / len(sub)) if t is not None else "— (sin umbral)",
                             K.pct(sum(1 for i in sub if t is not None and i["conf_pequeno"] >= t) / len(sub), 0)])
    run.summary({"recomendacion": recomend})
    run.section(f"Cascada {pe} → {gr}", K.table(["decisión", "umbral", "razón umbral", "cobertura cal", "resuelve el pequeño (test)", "acierto grande solo", "acierto cascada",
                                                   "ahorro ms", "tokens procesados vs grande solo (est.)", "ms pequeño/grande", "fuga fuera de ámbito (pequeño)", "rechazo grande", "AUROC", "recomendación"], filas))
    run.section("Precisión por segmento de dificultad (test)", K.table(["decisión", "dificultad", "n", "pequeño solo", "grande solo", "cascada", "resuelve el pequeño"], dif_rows))
    for n, r in recomend.items():
        if r["activar"]:
            run.finding("info", f"{n}: ACTIVAR la cascada ({pe}→{gr}): ahorro de cómputo medido sin pérdida de precisión > {K.pct(args.tolerancia, 0)} y fuga controlada.")
        elif r["motivo"] in ("umbral_no_certifica", "prueba_insuficiente"):
            run.finding("aviso", f"{n}: no activar la cascada ({r['motivo']}) → sin umbral certificado a {args.objetivo} el pequeño no puede resolver solo; ampliar el banco o usar siempre el grande.")
        elif r["motivo"] == "perdida_de_precision":
            run.finding("aviso", f"{n}: la cascada pierde precisión frente al grande solo → no activar; subir el objetivo del umbral.")
        elif r["motivo"] == "sin_ahorro":
            run.finding("aviso", f"{n}: la cascada no ahorra cómputo (el pequeño casi nunca supera el umbral) → no activar.")
        else:
            run.finding("alarma", f"{n}: no activar la cascada: {r['motivo']} → el pequeño deja pasar entradas fuera de ámbito con confianza alta (o no hay ejemplos fuera de ámbito suficientes para demostrar lo contrario); mantener la pregunta a la persona o el grande.")
    if not any(v["activar"] for v in recomend.values()):
        run.finding("aviso", "Ninguna decisión justifica la cascada con estos bancos: no activarla (el coste extra del pequeño no se compensa).")


def main(argv=None) -> int:
    rc = rt.module_main(MODULE, run_fn, argv, extra_args=extra)
    return 0 if rc == 1 else rc            # «fallo» = ejemplo mal clasificado (medida), no error del módulo


if __name__ == "__main__":
    sys.exit(main())
