"""mlops/report.py — informe de auditoría MLOps exportable (ENV-MLOPS-05): registro, A/B, feedback, calidad/drift y evaluaciones.

Un solo documento JSON (o Markdown) con hash SHA-256 del contenido: quien lo reciba puede comprobar que no se tocó después.
Sin contenido de conversaciones: solo cifras, ids de versión y nombres de modelo. Las partes que no existen se omiten con un
aviso en `missing`, nunca se inventan.
"""
from __future__ import annotations

import hashlib
import json
import time


def build(state) -> dict:
    """`state` es `app.state` (o cualquier objeto con los almacenes como atributos)."""
    rep: dict = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "version": 1, "missing": []}

    def parte(nombre: str, fn):
        try:
            v = fn()
        except Exception as exc:                                       # noqa: BLE001 — una parte rota no tumba el informe
            rep["missing"].append(f"{nombre}: {type(exc).__name__}")
            return
        if v is None:
            rep["missing"].append(nombre)
        else:
            rep[nombre] = v

    reg = getattr(state, "model_registry", None)
    # sin su propia fecha: el hash de este informe solo cambia si cambia el contenido
    parte("registry", lambda: {k: v for k, v in reg.audit_report().items() if k != "generated_at"} if reg else None)
    ab = getattr(state, "ab_testing", None)
    parte("ab_experiments", lambda: {e["id"]: ab.results(e["id"]) for e in ab.list()} if ab else None)
    fb = getattr(state, "feedback_store", None)
    parte("feedback", lambda: ({k: v for k, v in fb.stats().items() if k != "recent"}) if fb else None)
    qh = getattr(state, "quality_history", None)
    parte("quality", lambda: {"slo": qh.assess_slo(), "alerts": qh.drift_alerts(), "points": len(qh.series())} if qh else None)
    eh = getattr(state, "eval_history", None)
    parte("evaluations", lambda: {"models": eh.models(), "regressions": eh.regressions(),
                                  "latest": {m: eh.compare(m) for m in eh.models()}} if eh else None)
    raw = json.dumps({k: v for k, v in rep.items() if k != "generated_at"}, sort_keys=True, ensure_ascii=False, default=str).encode()
    rep["sha256"] = hashlib.sha256(raw).hexdigest()
    return rep


def to_markdown(rep: dict) -> str:
    L = [f"# Informe MLOps · {rep['generated_at']}", f"Integridad (SHA-256 del contenido): `{rep['sha256']}`", ""]
    r = rep.get("registry")
    if r:
        L += ["## Registro de modelos", f"Política: {json.dumps(r['policy'])}", f"En producción: {r.get('production') or '—'}", ""]
        L += ["| modelo | versión | estado | score | digest | creado por | aprobación |", "|---|---|---|---|---|---|---|"]
        for v in r["versions"]:
            L.append(f"| {v['model']} | {v['version']} | {v['stage']} | {v.get('eval_score')} | {(v.get('digest') or '')[:12]} | "
                     f"{v.get('created_by')} | {(v.get('approval') or {}).get('state', '—')} |")
        for x in r.get("regressions") or []:
            L.append(f"\n- REGRESIÓN: {x['model']} {x['version']} Δ={x['delta']} frente a producción")
        L.append("")
    q = rep.get("quality")
    if q:
        L += ["## Calidad y drift", *(f"- {a['title']}" for a in q["alerts"]), "" if q["alerts"] else "- sin alertas", ""]
    e = rep.get("evaluations")
    if e:
        L += ["## Evaluaciones", f"Modelos con histórico: {', '.join(e['models']) or '—'}"]
        for c in e["regressions"]:
            L.append(f"- {c['model']}: " + "; ".join(f"{x['benchmark']} {x['from']}→{x['to']}" for x in c["regressions"])
                     + (" (digest distinto)" if c["digest_changed"] else "") + (" (código del harness distinto)" if c["code_changed"] else ""))
        L.append("")
    f = rep.get("feedback")
    if f:
        L += ["## Feedback", f"Votos {f.get('total')} · satisfacción {f.get('satisfaction')}", ""]
    if rep["missing"]:
        L += ["## No disponible", *(f"- {m}" for m in rep["missing"])]
    return "\n".join(L) + "\n"
