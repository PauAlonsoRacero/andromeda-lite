"""decide_thresholds (R2): umbral con garantía estadística (DC-04, core/decision_guarantees.py) sobre los bancos.

Por (modelo, decisión) y objetivo de acierto 0,90 / 0,95 / 0,99 con alfa 0,05: Clopper-Pearson + Bonferroni (≤50 candidatos) sobre la
partición de calibración (confianza tras la temperatura de DC-03), cobertura certificada, AURC, AUROC, cobertura/acierto REALES en test,
comparación con el umbral fijo 0,5 (violaciones reales) y cuántos ejemplos harían falta para certificar cada objetivo."""
from __future__ import annotations

import sys

from scripts.real import rt
from scripts.real import _decide_common as K
from app.core import decide as D
from app.core import decision_guarantees as G
from app.eval import calibration as C

MODULE = {"name": "decide_thresholds", "profiles": ["quick", "full"], "needs": ["ollama"], "est_minutes": {"quick": 4, "full": 12},
          "help": "Umbral certificado DC-04 (Clopper-Pearson + Bonferroni) para acierto 0,90/0,95/0,99: cobertura, AURC, AUROC, test real, umbral fijo 0,5 y ejemplos necesarios."}
OBJETIVOS = (0.90, 0.95, 0.99)
ALPHA = 0.05


def temperatura(recs, labels, model, args) -> tuple[float, bool]:
    ev = C.evaluar(K.muestras(recs), labels, model=model, quant=args.quant, min_cal=args.min_cal, min_test=args.min_test)
    return (ev["temperatura"], True) if ev["aceptada"] else (1.0, False)


def analizar(model: str, nombre: str, banco: dict, recs: list[dict], args) -> dict:
    labels = D.etiquetas(len(banco["opciones"]) + 1)
    t, calibrada = temperatura(recs, labels, model, args)
    cal, nin_cal = K.conf_pairs(recs, labels, t, "calibracion")
    tst, nin_tst = K.conf_pairs(recs, labels, t, "test")
    raw_tst, _ = K.conf_pairs(recs, labels, 1.0, "test")
    n_all_test = sum(1 for r in recs if r["particion"] == "test")
    out = {"model": model, "decision": nombre, "T": t, "calibrada": calibrada, "n_cal": len(cal), "n_test": len(tst), "ninguna_test": nin_tst,
           "n_test_total": n_all_test, "auroc_test": G.auroc(tst) if tst else None, "aurc_test": G.aurc(tst) if tst else None,
           "acierto_global_test": K.mean([1.0 if ok else 0.0 for _, ok in tst]), "objetivos": {}, "fijo": {}}
    for obj in OBJETIVOS:
        res = G.certificar_umbral(cal, objetivo=obj, alpha=ALPHA, calibrada=calibrada, min_calibracion=args.min_cal)
        ev = G.evaluar_en_prueba(res, tst)
        mejor = max(res.candidatos, key=lambda c: c.cota_inferior) if res.candidatos else None
        err = (1 - mejor.aciertos / mejor.n) if mejor and mejor.n else None
        a_adj = res.alpha_ajustado or ALPHA
        out["objetivos"][str(obj)] = {
            "automatizar": res.automatizar, "razon": res.razon, "umbral": res.umbral, "cobertura_cal": res.cobertura_certificada,
            "cobertura_test_validas": ev["cobertura"], "cobertura_test_total": (ev["automatizados"] / n_all_test) if n_all_test else 0.0,
            "acierto_test": ev["acierto"], "cumple_en_test": ev["cumple_objetivo"], "n_auto_test": ev["automatizados"], "cota_inferior": res.cota_inferior,
            "mejor_cota": res.mejor_cota_alcanzada, "n_candidatos": res.n_candidatos, "alpha_ajustado": a_adj, "auroc_cal": res.auroc, "aurc_cal": res.aurc,
            "ece_cal": res.ece, "n_min_sin_errores": K.n_necesario(obj, a_adj, 0.0),
            "n_min_con_error_observado": K.n_necesario(obj, a_adj, err) if err is not None else None, "error_mejor_candidato": err,
            "n_cal_necesarios_est": None}
        o = out["objetivos"][str(obj)]
        if mejor and mejor.n and o["n_min_con_error_observado"]:
            o["n_cal_necesarios_est"] = int(round(o["n_min_con_error_observado"] / (mejor.n / max(1, len(cal)))))
        # umbral fijo 0,5: ¿se cumple el objetivo en test? (sobre la confianza calibrada y sobre la cruda)
        for nom, pares in (("calibrada", tst), ("cruda", raw_tst)):
            sel = [ok for c, ok in pares if c >= 0.5]
            ac = (sum(sel) / len(sel)) if sel else None
            out["fijo"].setdefault(nom, {})[str(obj)] = {"n": len(sel), "acierto": ac, "viola": (ac is not None and ac < obj), "cobertura": len(sel) / n_all_test if n_all_test else 0.0}
    return out


def run_fn(run, env, args, models):
    models = K.models_for(args, models, run, env)
    banks = K.load_banks(args.banks)
    K.fix_meta(run, args, models)
    run.summary({"bancos": {n: len(b["ejemplos"]) for n, b in banks.items()}, "banco_hash": K.bank_version(banks), "modelos": models, "objetivos": list(OBJETIVOS),
                 "alpha": ALPHA, "max_candidatos": G.MAX_CANDIDATOS, "min_cal": args.min_cal, "reps": K.reps_of(args)})
    recs = K.collect_all(env, args, models, banks)
    K.log_records(run, recs)
    ana = [analizar(m, n, banks[n], recs[m][n], args) for m in models for n in banks]
    run.summary({"umbrales": ana})
    for a in ana:
        for obj, o in a["objetivos"].items():
            run.case(f"{a['model']}|{a['decision']}|obj{obj}", ok=(o["cumple_en_test"] if o["automatizar"] else None), detail=f"{o['razon']} umbral={o['umbral']}",
                     metrics={"cobertura_test_total": o["cobertura_test_total"], "cobertura_cal": o["cobertura_cal"]}, raw=o, tags={"group": "umbrales"})
    for obj in OBJETIVOS:
        rows = []
        for a in ana:
            o = a["objetivos"][str(obj)]
            f_c, f_r = a["fijo"]["calibrada"][str(obj)], a["fijo"]["cruda"][str(obj)]
            rows.append([a["model"], a["decision"], "SÍ" if o["automatizar"] else "no", K.num(o["umbral"], 3) if o["umbral"] is not None else "—", o["razon"],
                         K.pct(o["cobertura_cal"], 0), K.pct(o["cobertura_test_total"], 0), K.pct(o["acierto_test"]) if o["acierto_test"] is not None else "—",
                         {True: "sí", False: "NO", None: "—"}[o["cumple_en_test"]], K.num(o["mejor_cota"], 3),
                         f"{K.pct(f_c['acierto'])}{' VIOLA' if f_c['viola'] else ''}", f"{K.pct(f_r['acierto'])}{' VIOLA' if f_r['viola'] else ''}",
                         o["n_min_sin_errores"] or ">20000", o["n_min_con_error_observado"] or "imposible"])
        run.section(f"Objetivo de acierto {obj} (alfa {ALPHA})", K.table(
            ["modelo", "decisión", "certifica", "umbral", "razón", "cobertura cal", "automatizado en test", "acierto test", "cumple", "mejor cota CP",
             "umbral 0,5 (calibrada)", "umbral 0,5 (cruda)", "n auto. sin errores", "n auto. con error obs."], rows))
    # tabla «% automatizado por nivel de garantía» (media entre decisiones, por modelo)
    rows = []
    for m in models:
        fila = [m]
        for obj in OBJETIVOS:
            xs = [a["objetivos"][str(obj)] for a in ana if a["model"] == m]
            fila.append(f"{sum(1 for o in xs if o['automatizar'])}/{len(xs)} decisiones · {K.pct(K.mean([o['cobertura_test_total'] for o in xs]), 0)} auto. en test")
        rows.append(fila)
    run.section("Qué % de decisiones se automatiza a cada nivel de garantía", K.table(["modelo"] + [f"≥{o}" for o in OBJETIVOS], rows))
    run.section("Ranking de la confianza (test)", K.table(["modelo", "decisión", "AUROC", "AURC", "acierto global", "n test (auto.)", "«ninguna» en test"],
                [[a["model"], a["decision"], K.num(a["auroc_test"], 3), K.num(a["aurc_test"], 3), K.pct(a["acierto_global_test"]), a["n_test"], a["ninguna_test"]] for a in ana]))
    # hallazgos
    for a in ana:
        tag = f"{a['model']} / {a['decision']}"
        o95 = a["objetivos"]["0.95"]
        if not o95["automatizar"]:
            need = o95["n_cal_necesarios_est"]
            run.finding("aviso", f"{tag}: sin umbral que certifique el 95 % ({o95['razon']}; mejor cota CP {K.num(o95['mejor_cota'], 2)}) → no automatizar, preguntar"
                                 + (f"; harían falta ≈{need} ejemplos de calibración (≥{o95['n_min_con_error_observado']} automatizados con la tasa de error observada)" if need else
                                    f"; ni con banco infinito si el error de lo más confiable es ≥5 %") + ".")
        for obj, o in a["objetivos"].items():
            if o["automatizar"] and o["cumple_en_test"] is False:
                run.finding("alarma", f"{tag}: umbral certificado para {obj} pero en test el acierto real es {K.pct(o['acierto_test'])} (<{obj}) → puede ser mala suerte (alfa {ALPHA}) o deriva calibración/test; repetir con más test antes de automatizar.")
        v = [obj for obj, f in a["fijo"]["cruda"].items() if f["viola"]]
        if v and a["objetivos"]["0.95"]["automatizar"] is False:
            run.finding("info", f"{tag}: el umbral fijo 0,5 sobre la probabilidad cruda VIOLA los objetivos {', '.join(v)} en test; el certificado correctamente evita automatizar.")
        if a["auroc_test"] is not None and a["auroc_test"] < 0.70:
            run.finding("aviso", f"{tag}: AUROC test {K.num(a['auroc_test'], 2)} < 0,70 → la confianza casi no separa aciertos de errores: no usar como criterio de automatización.")
    if not any(f[0] != "info" for f in run.findings):
        run.finding("info", "Todas las decisiones certifican el 95 % con las reglas actuales.")


def main(argv=None) -> int:
    rc = rt.module_main(MODULE, run_fn, argv, extra_args=K.common_args)
    return 0 if rc == 1 else rc            # «fallo» = ejemplo mal clasificado (medida), no error del módulo


if __name__ == "__main__":
    sys.exit(main())
