"""skills/trajectory.py — NEW-113: analizador de trayectorias de sesiones consentidas con el CATÁLOGO de skills como entrada.

No es otro generador: orquesta los que ya existen (NEW-01 `from_runs.find_flows/build_proposal`, NEW-20 `repair.check_changes/
regression`) y decide, con un umbral de evidencia, entre tres salidas — todas válidas —:
  · **crear** (`kind: new`): exige DOS ocurrencias INDEPENDIENTES (sesiones distintas) del mismo procedimiento reutilizable que no
    cubra ya una skill del catálogo. Una sola sesión (aunque repita el flujo dos veces) no basta.
  · **actualizar** (`kind: update`): basta UNA ocurrencia fundamentada: una ejecución correcta que CARGÓ una skill del usuario y usó
    además herramientas reales que la skill no menciona. Se propone la edición mínima (un paso más en «Procedimiento»), con diff
    frente a la versión exacta; añadir una herramienta es ampliar capacidades y exige revisión explícita al aprobar.
  · **sin cambio** (`decision: none`): lo observado ya está cubierto, no hay evidencia suficiente o todo quedó excluido.
Entradas: ejecuciones de `from_runs.collect` (solo sesiones consentidas; nunca incógnito ni `learning: false`; redactadas), ya con
su motivo de exclusión: fallidas, sin verificar, con contenido sospechoso o con TAINT (instrucciones inyectadas/contenido externo).
Cada propuesta cita evidencia (sesión, ejecución, pasos), vuelve a pasar la redacción de secretos y la evaluación mecánica de
NEW-26 y, si se da `gate`, el gate NEW-112; lo que no pasa se DESCARTA con su motivo. Nada se guarda ni se activa aquí: las
propuestas van al ciclo de `skills/trial.py`, que las presenta como diff y crea versión nueva al aprobar (sin heredar permisos).
`applied`: huellas (`trial.fingerprint`) de lo ya propuesto o aplicado; no se repite tras reiniciar.
"""
from __future__ import annotations

import difflib
import re

from app.skills import from_runs, repair
from app.skills.trial import evaluate, fingerprint, text_sha

_TICK = re.compile(r"`([a-z][a-z0-9_]{1,59})`")


def catalog_from(reg) -> list[dict]:
    """Catálogo para el analizador: id, si es del usuario, cuerpo, herramientas de su procedimiento y versión exacta."""
    from app.skills.trial import skill_text
    out = []
    for sid, sk in sorted((getattr(reg, "skills", None) or {}).items()):
        proc = repair.section(sk.body or "", "Procedimiento") or (sk.body or "")
        txt = skill_text(reg, sid) if sk.user_created else None
        out.append({"id": sid, "user_created": bool(sk.user_created), "body": sk.body or "", "description": sk.description,
                    "tools": list(dict.fromkeys(_TICK.findall(proc))), "allowed_tools": list(sk.allowed_tools or []),
                    "version": text_sha(txt) if txt is not None else None})
    return out


def _covers(entry: dict, pattern: list[str]) -> bool:
    """La skill ya describe ese procedimiento: todas sus herramientas aparecen en su «Procedimiento», en el mismo orden."""
    k = 0
    for t in entry.get("tools") or []:
        if k < len(pattern) and t == pattern[k]:
            k += 1
    return k == len(pattern)


def _update_for(entry: dict, run: dict, known_tools: set[str] | None) -> dict | None:
    extra = []
    for i, s in enumerate(run.get("steps") or []):
        t = s["tool"]
        if t in from_runs.IGNORED_TOOLS or t in (run.get("denied") or []) or t in entry["tools"] or t in [x[0] for x in extra]:
            continue
        if known_tools is not None and t not in known_tools:
            continue
        extra.append((t, i))
    if not extra:
        return None
    base = entry["body"]
    new = base
    for t, i in extra:
        new = repair._add_to_section(new, "Procedimiento", f"- Si hace falta, `{t}` (visto en la sesión `{run['conv'][:40]}`, paso {i + 1}).")
    chk = repair.check_changes(base, new, entry["allowed_tools"], entry["allowed_tools"])
    cases = [{"run_id": run["run_id"], "tools": list(dict.fromkeys(s["tool"] for s in run["steps"]))}]
    reg = repair.regression(cases, base, new, known_tools)
    diff = "\n".join(difflib.unified_diff(base.splitlines(), new.splitlines(), "actual", "propuesta", lineterm=""))
    return {"kind": "update", "skill_id": entry["id"], "name": entry["id"], "description": entry["description"], "body": new,
            "base_body": base, "base_version": entry["version"], "base_allowed_tools": entry["allowed_tools"],
            "allowed_tools": entry["allowed_tools"], "added_tools": [t for t, _ in extra],
            "evidence": [{"conv": run.get("conv") or "", "run_id": run["run_id"], "steps": [i for _, i in extra]}],
            "support": 1, "regression_cases": cases, "regression": reg, "forbidden": chk["forbidden"], "capability": chk["capability"],
            "authorized": [], "diff": diff, "inherits_approvals": False}


def _redact(p: dict) -> dict:
    """Segunda pasada de redacción sobre lo que se va a proponer (la primera fue al leer)."""
    for k in ("body", "description"):
        txt, kinds = from_runs.scrub(p.get(k) or "")
        if kinds:
            p[k] = txt
            p.setdefault("redactions", {}).update(kinds)
    return p


def analyze(runs: list[dict], catalog: list[dict], *, known_tools: set[str] | None = None, pinned=(), gate=None,
            applied=frozenset(), current=None) -> dict:
    """{proposals, decisions, discarded, excluded}. `gate(p) -> {passed, reasons}` (NEW-112) para cada propuesta."""
    excluded: dict[str, int] = {}
    for r in runs:
        if r.get("excluded"):
            excluded[r["excluded"]] = excluded.get(r["excluded"], 0) + 1
    valid = [r for r in runs if not r.get("excluded")]
    decisions, cands = [], []
    used: set[str] = set()
    pins = set(pinned or ())
    by_id = {c["id"]: c for c in catalog}
    # 1) actualizar: una ocurrencia fundamentada basta
    for entry in catalog:
        occ = [r for r in valid if entry["id"] in (r.get("skills") or [])]
        if not occ:
            continue
        used |= {r["run_id"] for r in occ}
        if not entry["user_created"] or entry["id"] in pins:
            decisions.append({"decision": "none", "skill_id": entry["id"],
                              "reason": "pinned" if entry["id"] in pins else "not_user_skill", "runs": len(occ)})
            continue
        p = next((x for x in (_update_for(entry, r, known_tools) for r in occ) if x), None)
        if p is None:
            decisions.append({"decision": "none", "skill_id": entry["id"], "reason": "covered", "runs": len(occ)})
        else:
            cands.append(p)
    # 2) crear: dos ocurrencias independientes que el catálogo no cubra
    pool = [r for r in valid if r["run_id"] not in used]
    for fl in from_runs.find_flows(pool):
        n_ind = from_runs.independent(fl["runs"])
        cover = next((c["id"] for c in catalog if _covers(c, fl["pattern"])), None)
        if cover:
            decisions.append({"decision": "none", "pattern": fl["pattern"], "reason": "covered", "skill_id": cover})
            continue
        if n_ind < from_runs.MIN_RUNS:
            decisions.append({"decision": "none", "pattern": fl["pattern"], "reason": "single_session", "sessions": n_ind})
            continue
        p = from_runs.build_proposal(fl, all_runs=pool, known_tools=known_tools)
        txt = current(p["name"]) if current else None
        if txt is not None or p["name"] in by_id:
            decisions.append({"decision": "none", "pattern": fl["pattern"], "reason": "name_taken", "skill_id": p["name"]})
            continue
        cands.append(p)
    proposals, discarded = [], []
    for p in cands:
        p = _redact(p)
        if not (p.get("evidence") or p.get("sources")):
            discarded.append({"name": p.get("name"), "reasons": ["sin evidencia citada (sesión/paso)"]})
            continue
        if fingerprint(p) in applied:
            decisions.append({"decision": "none", "skill_id": p.get("name"), "reason": "already_proposed"})
            continue
        ev = evaluate(p, known_tools)
        if not ev["passed"]:
            discarded.append({"name": p.get("name"), "reasons": ev["problems"]})
            continue
        if gate is not None:
            g = gate(p) or {}
            p["gate"] = {"passed": bool(g.get("passed")), "reasons": list(g.get("reasons") or [])[:10], "real": bool(g.get("real"))}
            if not g.get("passed"):
                discarded.append({"name": p.get("name"), "reasons": ["gate NEW-112: " + str(m) for m in (g.get("reasons") or ["no pasa"])]})
                continue
        else:
            p["gate"] = {"passed": None, "reasons": ["pendiente: gate NEW-112 con modelo real antes de activarse sola"], "real": False}
        decisions.append({"decision": p["kind"], "skill_id": p.get("skill_id") or p.get("name")})
        proposals.append(p)
    if not proposals and not decisions:
        decisions.append({"decision": "none", "reason": "no_evidence"})
    return {"proposals": proposals, "decisions": decisions, "discarded": discarded, "excluded": excluded,
            "runs": len(runs), "usable": len(valid)}
