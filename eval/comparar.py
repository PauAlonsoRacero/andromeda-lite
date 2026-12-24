"""eval/comparar.py — informe de EVOLUCIÓN entre dos ejecuciones del banco (lote LOTE-R5-EVAL).

    python -m eval.comparar ANTES.json DESPUES.json [--md docs/dev/evolucion.md]
    python -m eval.evaluar --modo rapido --comparar ANTES.json        # al terminar, compara con la ejecución nueva

Acepta los dos formatos de eval/results:
  · `harness-multi-*.json` (eval.harness_multi): éxito por modelo y suite a partir de las UNIDADES (sin las «no aplicables»);
  · `evaluacion-*.json` (eval.evaluar): puntuación por modelo y benchmark (aciertos/n) de cada suite medida.
Por modelo y suite: antes y después con IC 95 % de Wilson, diferencia con su IC 95 % (Newcombe, método 10: híbrido de Wilson) y
«significativa» si ese IC no contiene 0. Comparabilidad:
  · «no comparable»: versión del banco distinta (sha de las tareas) o métrica distinta; las cifras se muestran, la diferencia no se juzga;
  · «con reservas»: mismo banco pero otro perfil/subconjunto (p. ej. Completo 3 reps vs Rápido) o banco tools v1 recalculado a v2;
  · «comparable»: mismo banco y mismo perfil.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
for _p in (RAIZ, RAIZ / "backend"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

SUITES_HARNESS = ("code", "tools", "har05", "inyeccion")
Z = 1.959964


def wilson(k: int, n: int) -> tuple[float | None, float | None]:
    if not n:
        return None, None
    p = k / n
    den = 1 + Z * Z / n
    c = (p + Z * Z / (2 * n)) / den
    m = Z * math.sqrt(p * (1 - p) / n + Z * Z / (4 * n * n)) / den
    return max(0.0, c - m), min(1.0, c + m)


def diferencia(k1: int, n1: int, k2: int, n2: int) -> dict:
    """p2 − p1 con IC 95 % de Newcombe (método 10). `significativa` = el IC no contiene 0."""
    if not n1 or not n2:
        return {"dif": None, "ic95": [None, None], "significativa": None}
    p1, p2 = k1 / n1, k2 / n2
    l1, u1 = wilson(k1, n1)
    l2, u2 = wilson(k2, n2)
    d = p2 - p1
    lo = d - math.sqrt((p2 - l2) ** 2 + (u1 - p1) ** 2)
    hi = d + math.sqrt((u2 - p2) ** 2 + (p1 - l1) ** 2)
    return {"dif": round(d, 4), "ic95": [round(lo, 4), round(hi, 4)], "significativa": bool(lo > 0 or hi < 0)}


def _de_harness(d: dict, nombre: str) -> dict:
    from eval import harness_multi as hm
    comp = d.get("comparabilidad") or {}
    recalculado = False
    if (comp.get("tareas_sha") or {}).get("tools") == hm.TOOLS_V1_SHA:
        d = hm.recalcular_tools_v2(d)                 # ambigua-* con las reglas de v2 (lo que se pueda rehacer con lo guardado)
        recalculado = True
    prm = d.get("parametros") or {}
    perfil = prm.get("perfil") or f"manual ({prm.get('reps') or '?'} reps, todas las tareas)"
    out: dict = {}
    for u in d.get("unidades") or []:
        if hm.no_aplica(u) or u.get("suite") not in SUITES_HARNESS:
            continue
        x = out.setdefault(u["modelo"], {}).setdefault(f"harness_{u['suite']}", {"k": 0, "n": 0})
        x["k"] += bool(u.get("exito"))
        x["n"] += 1
    sha = comp.get("tareas_sha") or {}
    for m, sx in out.items():
        for s, x in sx.items():
            suite = s.removeprefix("harness_")
            x.update(version=sha.get(suite), perfil=perfil, recalculado=recalculado and suite == "tools")
    return {"fichero": nombre, "tipo": "harness-multi", "fecha": d.get("fecha_inicio") or d.get("fecha"), "modelos": out,
            "commit": comp.get("commit")}


def _de_evaluacion(d: dict, nombre: str) -> dict:
    perfil = ((d.get("plan") or {}).get("harness") or {}).get("perfil") or d.get("modo")
    out: dict = {}
    for m, b in (d.get("modelos") or {}).items():
        for bid, r in (b.get("benchmarks") or {}).items():
            if r.get("estado") != "ok" or not isinstance(r.get("puntuacion"), (int, float)):
                continue
            n = int(r.get("n") or r.get("n_items") or 0)
            if not n:
                continue
            k = int(r["aciertos"]) if r.get("aciertos") is not None else int(round(float(r["puntuacion"]) * n))
            ds = r.get("dataset") or {}
            out.setdefault(m, {})[bid] = {"k": k, "n": n, "version": ds.get("revision"), "perfil": perfil if bid.startswith("harness_") else
                                         r.get("perfil"), "recalculado": False, "metodo": r.get("metodo")}
    return {"fichero": nombre, "tipo": "evaluacion", "fecha": d.get("fecha"), "modelos": out, "commit": None}


def cargar(path: Path) -> dict:
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    if d.get("herramienta") == "eval.harness_multi" or "unidades" in d:
        return _de_harness(d, Path(path).name)
    return _de_evaluacion(d, Path(path).name)


def comparar(antes: dict, despues: dict) -> dict:
    filas = []
    for m in sorted(set(antes["modelos"]) | set(despues["modelos"])):
        a_m, d_m = antes["modelos"].get(m) or {}, despues["modelos"].get(m) or {}
        for s in sorted(set(a_m) | set(d_m)):
            a, d = a_m.get(s), d_m.get(s)
            f = {"modelo": m, "suite": s, "antes": a, "despues": d}
            if not a or not d:
                f.update(comparabilidad="sin par", motivo="solo medido en " + ("la de después" if d else "la de antes"))
                filas.append(f)
                continue
            for x in (a, d):
                x["p"] = round(x["k"] / x["n"], 4)
                x["ic95"] = [round(v, 4) for v in wilson(x["k"], x["n"])]
            motivos = []
            if a.get("version") and d.get("version") and a["version"] != d["version"] and not (a.get("recalculado") or d.get("recalculado")):
                f["comparabilidad"] = "no comparable"
                motivos.append(f"versión del banco distinta ({a['version']} → {d['version']})")
            else:
                f["comparabilidad"] = "comparable"
                if a.get("recalculado") or d.get("recalculado"):
                    motivos.append("banco tools v1 recalculado a v2 (aproximado)")
                if (a.get("perfil") or "") != (d.get("perfil") or ""):
                    motivos.append(f"perfil distinto ({a.get('perfil')} → {d.get('perfil')}): subconjunto y repeticiones distintos")
                if motivos:
                    f["comparabilidad"] = "con reservas"
            f["motivo"] = "; ".join(motivos)
            f.update(diferencia(a["k"], a["n"], d["k"], d["n"]))
            if f["comparabilidad"] == "no comparable":
                f["significativa"] = None
            filas.append(f)
    return {"antes": {k: antes[k] for k in ("fichero", "tipo", "fecha")}, "despues": {k: despues[k] for k in ("fichero", "tipo", "fecha")},
            "filas": filas}


def _pct(x) -> str:
    return "—" if x is None else f"{100 * x:.1f}"


def _celda(x: dict | None) -> str:
    if not x:
        return "—"
    if "p" not in x:
        x = {**x, "p": x["k"] / x["n"], "ic95": list(wilson(x["k"], x["n"]))}
    return f"{_pct(x['p'])} [{_pct(x['ic95'][0])}–{_pct(x['ic95'][1])}] ({x['k']}/{x['n']})"


def a_markdown(c: dict, titulo: str | None = None) -> str:
    a, d = c["antes"], c["despues"]
    L = [f"# {titulo or 'Evolución del banco'}", "",
         f"- Antes: `{a['fichero']}` ({a['tipo']}, {a['fecha']}) · después: `{d['fichero']}` ({d['tipo']}, {d['fecha']})",
         "- Por modelo y suite: % de éxito con IC 95 % de Wilson (aciertos/n); diferencia en puntos con IC 95 % de Newcombe. "
         "«Sí» = el IC de la diferencia no contiene 0. Con «no comparable» la diferencia no se juzga.", "",
         "| modelo | suite | antes % [IC 95] | después % [IC 95] | dif. pp [IC 95] | ¿significativa? | comparabilidad |",
         "|---|---|---|---|---|---|---|"]
    for f in c["filas"]:
        if f["comparabilidad"] == "sin par":
            continue
        dif = "—" if f.get("dif") is None else f"{100 * f['dif']:+.1f} [{100 * f['ic95'][0]:+.1f}, {100 * f['ic95'][1]:+.1f}]"
        sig = {True: "**sí**", False: "no", None: "—"}[f.get("significativa")]
        comp = f["comparabilidad"] + (f": {f['motivo']}" if f.get("motivo") else "")
        L.append(f"| {f['modelo']} | {f['suite']} | {_celda(f['antes'])} | {_celda(f['despues'])} | {dif} | {sig} | {comp} |")
    sin = [f for f in c["filas"] if f["comparabilidad"] == "sin par"]
    if sin:
        L += ["", "Sin par (solo en una de las dos): " + ", ".join(f"{f['modelo']} · {f['suite']} ({f['motivo']})" for f in sin)]
    sig = [f for f in c["filas"] if f.get("significativa")]
    L += ["", "## Resumen", ""]
    if sig:
        for f in sig:
            L.append(f"- {f['modelo']} · {f['suite']}: {'mejora' if f['dif'] > 0 else 'empeora'} {100 * f['dif']:+.1f} pp "
                     f"({f['comparabilidad']}{': ' + f['motivo'] if f.get('motivo') else ''})")
    else:
        L.append("- Ninguna diferencia significativa entre las filas comparables.")
    return "\n".join(L) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.comparar", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("antes")
    ap.add_argument("despues")
    ap.add_argument("--md", default="", help="escribe el informe en este .md (si no, por pantalla)")
    ap.add_argument("--titulo", default="")
    a = ap.parse_args(argv)
    c = comparar(cargar(Path(a.antes)), cargar(Path(a.despues)))
    txt = a_markdown(c, a.titulo or None)
    if a.md:
        from app.core.fsutil import atomic_write_text
        Path(a.md).parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(Path(a.md), txt)
        print(f"Informe: {a.md}")
    else:
        print(txt)
    return 0


if __name__ == "__main__":
    sys.exit(main())
