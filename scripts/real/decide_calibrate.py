"""decide_calibrate (R2): calibración por temperatura (DC-03, eval/calibration.py) por (modelo, decisión).

Ajusta T con la partición «calibracion» y evalúa en «test»: NLL, ECE (10 y 15 bins), Brier, curva de fiabilidad (puntos para dibujar), AUROC.
Guarda el registro con el hash (modelo, cuantización, prompt, etiquetas) en un CalibrationStore y prueba la invalidación: cambiar la
cuantización, las etiquetas o la plantilla del prompt → `decide()` vuelve a «sin calibrar»."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from scripts.real import rt
from scripts.real import _decide_common as K
from app.core import decide as D
from app.eval import calibration as C

MODULE = {"name": "decide_calibrate", "profiles": ["quick", "full"], "needs": ["ollama"], "est_minutes": {"quick": 4, "full": 12},
          "help": "Temperatura DC-03 por (modelo, decisión): NLL, ECE 10/15, Brier, fiabilidad, AUROC en test; hashes e invalidación (prompt/etiquetas/cuantización)."}


def calibrar(model: str, nombre: str, banco: dict, recs: list[dict], args) -> dict:
    labels = D.etiquetas(len(banco["opciones"]) + 1)
    ms = K.muestras(recs)
    ev = C.evaluar(ms, labels, model=model, quant=args.quant, min_cal=args.min_cal, min_test=args.min_test, pregunta=banco.get("pregunta"))
    t = ev["temperatura"] if ev["aceptada"] else 1.0
    cal, tst = [m for m in ms if m.particion == "calibracion"], [m for m in ms if m.particion == "test"]
    out = {"model": model, "decision": nombre, "registro": ev, "n_total": len(recs), "n_completos": len(ms), "T_ajustada": ev["temperatura"], "T_usada": t}
    if tst:
        for tag, tt in (("antes", 1.0), ("despues", t)):
            out[f"ece15_{tag}"] = C.ece(tst, labels, tt, bins=15)
            pares = K.conf_pairs([r for r in recs if r["particion"] == "test"], labels, tt, "test")[0]
            out[f"auroc_{tag}"] = K.G.auroc(pares) if pares else None
        out["curva_antes"], out["curva_despues"] = K.reliability(tst, labels, 1.0), K.reliability(tst, labels, t)
        out["nll_cal_antes"], out["nll_cal_despues"] = C.nll(cal, labels, 1.0), C.nll(cal, labels, t)
    return out


def invalidacion(model: str, banco: dict, recs: list[dict], res: dict, store: C.CalibrationStore, args) -> dict:
    """Reproduce (con los logprobs crudos guardados) la misma decisión con la temperatura guardada y con tres cambios que deben invalidarla."""
    if not res["registro"]["aceptada"]:
        return {"aplicable": False, "motivo": "la calibración no fue aceptada (sin calibrar de partida)"}
    item = next((r for r in recs if r["completo"] and not r["fuera_de_ambito"]), None)
    if item is None:
        return {"aplicable": False, "motivo": "sin ejemplo con logprobs completos"}
    top = [{"token": l, "logprob": v} for l, v in item["logprobs"].items()]
    estado = next(e["estado"] for e in banco["ejemplos"] if e["id"] == item["ex_id"])

    async def gen(prompt, **kw):
        return {"top_logprobs": top}
    opciones = list(banco["opciones"])
    pr = store.parametros(model, args.quant, len(opciones), banco["pregunta"])

    def llamar(**kw):
        base = dict(generate=gen, backend_id="ollama", model=model, quant=args.quant, caps=lambda b, m: True, **pr)
        base.update(kw)
        return asyncio.run(D.decide(estado, banco["pregunta"], opciones, banco["riesgo"], **base))
    out = {"aplicable": True, "hash_guardado": res["registro"]["hash"], "T": pr.get("temperatura")}
    out["igual"] = llamar()["calibrada"]
    out["otra_cuantizacion"] = llamar(quant=(args.quant or "") + "-q4_alt")["calibrada"]
    out["otro_modelo"] = llamar(model=model + ":otro")["calibrada"]
    # etiquetas distintas = distinto nº de opciones (se pasa una opción de más con los mismos logprobs)
    op2 = opciones + ["opción extra"]
    out["otras_etiquetas"] = asyncio.run(D.decide(estado, banco["pregunta"], op2, banco["riesgo"], generate=gen, backend_id="ollama", model=model, quant=args.quant,
                                                    caps=lambda b, m: True, **pr))["calibrada"]
    viejo = D.PLANTILLA
    try:
        D.PLANTILLA = viejo + "\n(otra versión de la plantilla)"
        out["plantilla_cambiada"] = llamar()["calibrada"]
    finally:
        D.PLANTILLA = viejo
    out["pregunta_cambiada"] = asyncio.run(D.decide(
        estado, banco["pregunta"] + " (reformulada)", opciones, banco["riesgo"], generate=gen, backend_id="ollama", model=model, quant=args.quant,
        caps=lambda b, m: True, **pr))["calibrada"]
    out["correcto"] = bool(out["igual"]) and not any(out[k] for k in ("otra_cuantizacion", "otro_modelo", "otras_etiquetas", "plantilla_cambiada"))
    out["pregunta_no_invalida"] = bool(out["pregunta_cambiada"])
    return out


def run_fn(run, env, args, models):
    models = K.models_for(args, models, run, env)
    banks = K.load_banks(args.banks)
    K.fix_meta(run, args, models)
    run.summary({"bancos": {n: len(b["ejemplos"]) for n, b in banks.items()}, "banco_hash": K.bank_version(banks), "modelos": models,
                 "min_cal": args.min_cal, "min_test": args.min_test, "quant": args.quant, "reps": K.reps_of(args)})
    recs = K.collect_all(env, args, models, banks)
    K.log_records(run, recs)
    store = C.CalibrationStore(run.out / "decide_calibration_store.json")
    res_all, inv_all = [], []
    for m in models:
        for n, banco in banks.items():
            r = calibrar(m, n, banco, recs[m][n], args)
            store.guardar(r["registro"])
            res_all.append(r)
            inv_all.append((m, n, invalidacion(m, banco, recs[m][n], r, store, args)))
    run.summary({"calibracion": [{k: v for k, v in r.items() if k not in ("curva_antes", "curva_despues")} for r in res_all],
                 "curvas_fiabilidad": {f"{r['model']}|{r['decision']}": {"antes": r.get("curva_antes"), "despues": r.get("curva_despues")} for r in res_all},
                 "invalidacion": {f"{m}|{n}": i for m, n, i in inv_all}, "hashes": {f"{r['model']}|{r['decision']}": r["registro"]["hash"] for r in res_all}})
    rows = []
    for r in res_all:
        g = r["registro"]
        rows.append([r["model"], r["decision"], f"{g['n_calibracion']}/{g['n_test']}", g["marca"], K.num(r["T_ajustada"], 2),
                     f"{K.num(g.get('nll_test_antes'))}→{K.num(g.get('nll_test_despues'))}", f"{K.num(g.get('ece_test_antes'))}→{K.num(g.get('ece_test_despues'))}",
                     f"{K.num(r.get('ece15_antes'))}→{K.num(r.get('ece15_despues'))}", f"{K.num(g.get('brier_test_antes'))}→{K.num(g.get('brier_test_despues'))}",
                     f"{K.num(r.get('auroc_antes'), 2)}→{K.num(r.get('auroc_despues'), 2)}", g["hash"][:10]])
    run.section("Calibración por temperatura (antes → después, en test)", K.table(["modelo", "decisión", "n cal/test", "marca", "T", "NLL", "ECE10", "ECE15", "Brier", "AUROC", "hash"], rows))
    for r in res_all:
        if r.get("curva_despues"):
            run.section(f"Curva de fiabilidad · {r['model']} · {r['decision']}", K.table(["bin", "n", "confianza media", "acierto"] , [
                [f"{b['bin'] / 10:.1f}–{(b['bin'] + 1) / 10:.1f}", b["n"], K.num(b["conf"], 2), K.num(b["acc"], 2)] for b in r["curva_despues"] if b["n"]]))
    run.section("Invalidación (calibrada=True solo con el hash idéntico)", K.table(
        ["modelo", "decisión", "mismo hash", "otra cuant.", "otro modelo", "otras etiquetas", "plantilla distinta", "pregunta reformulada", "correcto"],
        [[m, n, i.get("igual"), i.get("otra_cuantizacion"), i.get("otro_modelo"), i.get("otras_etiquetas"), i.get("plantilla_cambiada"), i.get("pregunta_cambiada"),
          i.get("correcto") if i["aplicable"] else "n/a"] for m, n, i in inv_all]))
    for m, n, i in inv_all:
        run.case(f"{m}|{n}|invalidacion", ok=i.get("correcto") if i["aplicable"] else None, detail=str(i), tags={"group": "invalidacion"})
    # hallazgos
    for r in res_all:
        g, tag = r["registro"], f"{r['model']} / {r['decision']}"
        if not g["aceptada"]:
            run.finding("aviso", f"{tag}: {g['motivo']} → sigue «sin calibrar»; ampliar el banco (≥30 de calibración y ≥20 de test) o comprobar que el modelo devuelve logprobs completos.")
            continue
        if g["ece_test_despues"] > 0.05:
            run.finding("aviso", f"{tag}: ECE test {K.num(g['ece_test_despues'])} > 0,05 tras calibrar → subir el tamaño del banco (más ejemplos de calibración) antes de fiarse de la probabilidad.")
        if g.get("ece_empeora"):
            run.finding("aviso", f"{tag}: el ECE empeora tras calibrar ({K.num(g['ece_test_antes'])}→{K.num(g['ece_test_despues'])}) aunque la NLL mejora: aceptar solo por NLL, pero vigilar con más test.")
        if r["T_ajustada"] > 3 or r["T_ajustada"] < 0.4:
            run.finding("aviso", f"{tag}: T={K.num(r['T_ajustada'], 2)} extrema (fuera de 0,4–3) → el modelo está muy sobre/infraconfiado; revisar el prompt de la decisión o el modelo.")
        if g["n_calibracion"] < 30 or g["n_test"] < 20:
            run.finding("info", f"{tag}: banco por debajo del mínimo del producto ({g['n_calibracion']}/30 cal, {g['n_test']}/20 test): en producción quedaría «sin calibrar».")
        if r["n_completos"] < 0.9 * r["n_total"]:
            run.finding("aviso", f"{tag}: solo {r['n_completos']}/{r['n_total']} decisiones con logprobs completos → muestras descartadas; revisar top_logprobs y nº de opciones (>19 opciones no caben en 20).")
    for m, n, i in inv_all:
        if i["aplicable"] and not i["correcto"]:
            run.finding("alarma", f"{m} / {n}: la invalidación FALLA (la calibración sigue vigente tras cambiar cuantización/modelo/etiquetas/plantilla): {i}")
    if any(i.get("pregunta_no_invalida") for _, _, i in inv_all):
        run.finding("aviso", "El hash de calibración NO incluye el texto de la pregunta/estado de la decisión (solo modelo, cuantización, plantilla y etiquetas): si cambias la pregunta de una decisión, recalibra a mano (gancho de producto sugerido: añadir la pregunta al hash).")
    if not any(f[0] != "info" for f in run.findings):
        run.finding("info", "Calibración e invalidación dentro de los umbrales de alarma.")


def main(argv=None) -> int:
    rc = rt.module_main(MODULE, run_fn, argv, extra_args=K.common_args)
    return 0 if rc == 1 else rc            # «fallo» = ejemplo mal clasificado (medida), no error del módulo


if __name__ == "__main__":
    sys.exit(main())
