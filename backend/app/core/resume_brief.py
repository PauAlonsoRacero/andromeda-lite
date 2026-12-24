"""core/resume_brief.py — PMN-016: vista «Al retomar» derivada de EVENTOS versionados (RunEvent) y artefactos con revisión.

Reglas:
  · El estado sale SOLO de eventos: `run.completed` = terminado (producido); el lenguaje del asistente (`message.delta`, «ya está
    hecho») NUNCA marca nada como hecho ni como verificado.
  · «Verificado» exige un `tool.finished` con ok=True de una herramienta de verificación (tests/lint/build…). Test no ejecutado
    o fallido = «sin verificar».
  · Cada estado y decisión lleva referencia (`run:<id>#<seq>`, `artifact:<id>@<rev>`); una decisión sin referencia no se lista.
  · El resumen guarda las marcas (run → último seq): si hay eventos nuevos queda obsoleto (`is_stale`).
  · Las correcciones del usuario se devuelven como PROPUESTAS de nota de memoria: no son permisos ni aprueban nada.
  · Markdown: por defecto SIN contenido privado (títulos, textos, rutas): solo ids, estados y referencias.
Sin I/O: la función recibe los datos ya leídos; no crea otra fuente de verdad sobre el avance.
"""
from __future__ import annotations

import re

VERIFY_TOOLS = re.compile(r"(test|pytest|lint|build|typecheck|verify|check)", re.I)
_ESTADOS = {"run.completed": "terminado", "run.failed": "fallido", "run.cancelled": "cancelado"}


def _state(evs: list[dict]) -> tuple[str, str | None]:
    tipos = [e["type"] for e in evs]
    for t, s in _ESTADOS.items():
        if t in tipos:
            return s, None
    ult = evs[-1]
    if ult["type"] == "approval.required":
        return "esperando_aprobacion", ult["payload"].get("action")
    return "en_curso", None


def _verification(evs: list[dict]) -> str:
    fin = [e for e in evs if e["type"] == "tool.finished" and VERIFY_TOOLS.search(str(e["payload"].get("tool") or ""))]
    if not fin:
        return "sin_verificar"
    return "verificado" if all(e["payload"].get("ok") is True for e in fin) else "fallo_verificacion"


def build(runs: list[dict], *, last_visit: str = "", decisions: list[dict] | None = None,
          corrections: list[dict] | None = None) -> dict:
    """`runs`: [{run_id, title, events:[{seq,type,timestamp,payload}]}]. `last_visit`: ISO (vacío = todo es nuevo)."""
    cambios, bloqueos, artefactos, marcas = [], [], [], {}
    for r in runs:
        evs = sorted((r.get("events") or []), key=lambda e: e["seq"])
        if not evs:
            continue
        rid = r["run_id"]
        marcas[rid] = evs[-1]["seq"]
        nuevos = [e for e in evs if not last_visit or str(e.get("timestamp") or "") > last_visit]
        if not nuevos:
            continue
        estado, accion = _state(evs)
        ref = f"run:{rid}#{evs[-1]['seq']}"
        item = {"run_id": rid, "title": str(r.get("title") or ""), "state": estado, "verification": _verification(evs),
                "ref": ref, "new_events": len(nuevos)}
        cambios.append(item)
        if estado in ("esperando_aprobacion", "fallido"):
            bloqueos.append({"run_id": rid, "state": estado, "action": accion, "ref": ref})
        for e in nuevos:
            if e["type"] == "artifact.ready":
                p = e["payload"]
                artefactos.append({"artifact_id": p["artifact_id"], "kind": p.get("kind"), "path": p.get("path") or "",
                                   "title": p.get("title") or "", "ref": f"artifact:{p['artifact_id']}@{p.get('revision', '?')}",
                                   "run_ref": f"run:{rid}#{e['seq']}"})
    decididas = [{"id": d.get("id"), "text": str(d.get("text") or ""), "ref": d["ref"], "pinned": bool(d.get("pinned"))}
                 for d in (decisions or []) if isinstance(d, dict) and d.get("ref")]
    sin_ref = [d.get("id") for d in (decisions or []) if isinstance(d, dict) and not d.get("ref")]
    listos = [c for c in cambios if c["state"] == "terminado"]
    siguiente = (f"resolver {bloqueos[0]['ref']}" if bloqueos else
                 (f"revisar {listos[0]['ref']}" if listos else None))
    propuestas = [{"kind": "memory_note_proposal", "text": str(c.get("text") or "")[:400], "grants_authority": False}
                  for c in (corrections or []) if isinstance(c, dict) and str(c.get("text") or "").strip()]
    return {"since": last_visit, "changes": cambios, "blockers": bloqueos, "artifacts": artefactos, "decisions": decididas,
            "decisions_without_ref": sin_ref, "next_step": siguiente, "memory_proposals": propuestas, "marks": marcas}


def is_stale(brief: dict, current_marks: dict[str, int]) -> bool:
    """Obsoleto si algún run tiene eventos posteriores a los que vio el resumen (o apareció uno nuevo)."""
    return any(int(current_marks.get(k, 0)) != int(v) for k, v in (brief.get("marks") or {}).items()) or \
        any(k not in (brief.get("marks") or {}) for k in current_marks)


def to_markdown(brief: dict, *, include_private: bool = False) -> str:
    """Exporta con referencias. Sin `include_private` no salen títulos, textos de decisión, rutas ni propuestas de memoria."""
    from app.core.runs.events import redact
    L = ["# Al retomar", ""]
    if brief.get("since"):
        L += [f"Desde: {brief['since']}", ""]
    L += ["## Cambios"]
    for c in brief["changes"]:
        t = f" — {redact(c['title'])}" if include_private and c["title"] else ""
        L.append(f"- `{c['run_id']}`{t}: {c['state']} ({c['verification'].replace('_', ' ')}) [{c['ref']}]")
    L += ["", "## Bloqueos"] + [f"- `{b['run_id']}`: {b['state']} [{b['ref']}]" for b in brief["blockers"]]
    L += ["", "## Artefactos listos"]
    for a in brief["artifacts"]:
        extra = f" — {redact(a['title'] or a['path'])}" if include_private and (a["title"] or a["path"]) else ""
        L.append(f"- `{a['artifact_id']}`{extra} [{a['ref']}]")
    L += ["", "## Decisiones aceptadas"]
    for d in brief["decisions"]:
        L.append(f"- {redact(d['text']) if include_private else '(contenido omitido)'} [{d['ref']}]")
    if brief["next_step"]:
        L += ["", f"## Próximo paso", f"- {brief['next_step']}"]
    return "\n".join(L) + "\n"
