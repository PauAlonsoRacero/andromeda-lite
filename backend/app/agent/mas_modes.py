"""agent/mas_modes.py — MAS-14 (parcial) ModeRegistry M00..M13 + plantillas M01, M03 y M10 sobre el motor común (maestro §4.2).

Lógica PURA e inyectable: los «agentes» son callables (en producción envuelven `TeamRun.run_child`; en tests son dobles). Cada plantilla
valida ENTRADAS (`validate_inputs`), ESTADOS (`ModeTracker`: solo transiciones declaradas) y SALIDA (`validate_output`) antes de devolver.
Estado por modo: IMPLEMENTADO (M01, M03, M10), BASELINE (M00 = agente único actual), PARCIAL (M04: solo el integrador MAS-06),
BLOQUEADO (necesita modelos/hardware reales o un árbitro humano para validarse) y PROPUESTA (declarado, sin ejecutor). `start` rechaza todo
lo que no sea IMPLEMENTADO: una ficha no ejecutable nunca finge correr.
"""
from __future__ import annotations

import hashlib
import inspect
import re
from dataclasses import dataclass, field

MAX_CORRECTIONS = 2
HUMAN_CHANNELS = ("ui", "api")
SEVERITIES = ("critical", "high", "medium", "low")


class ModeError(Exception):
    pass


class SourceUnavailable(Exception):
    """Una fuente no responde: M01 entrega parcial con laguna, no falla entero."""


_TYPES = {"str": lambda v: isinstance(v, str) and bool(v.strip()),
          "list[str]": lambda v: isinstance(v, list) and bool(v) and all(isinstance(x, str) and x.strip() for x in v),
          "list[dict]": lambda v: isinstance(v, list) and bool(v) and all(isinstance(x, dict) for x in v),
          "dict": lambda v: isinstance(v, dict) and bool(v)}


@dataclass(frozen=True)
class ModeSpec:
    id: str
    name: str
    status: str
    inputs: dict = field(default_factory=dict)            # clave → tipo de _TYPES
    states: tuple = ()
    transitions: dict = field(default_factory=dict)       # estado → estados permitidos
    outputs: tuple = ()
    note: str = ""


def _m(id_, name, status, note=""):
    return ModeSpec(id_, name, status, note=note)


_BLOQ = "requiere modelos/hardware reales o árbitro humano para validarse: no se marca implementado sin esa evidencia"
MODES: dict[str, ModeSpec] = {s.id: s for s in (
    _m("M00", "Agente único con skills", "BASELINE", "línea base: el AgentLoop actual; salida por defecto para tareas pequeñas/acopladas"),
    ModeSpec("M01", "Investigación fan-out/fan-in", "IMPLEMENTADO", {"question_set": "list[dict]", "corpus_refs": "list[str]"},
             ("start", "researching", "synthesizing", "complete", "partial", "failed"),
             {"start": ("researching",), "researching": ("synthesizing", "failed"), "synthesizing": ("complete", "partial", "failed")},
             ("status", "answers", "contradictions", "gaps")),
    _m("M02", "DAG de módulos independientes", "PROPUESTA", "falta ejecutor DAG (MAS-15) y worktrees"),
    ModeSpec("M03", "Implementación secuencial con doble revisión", "IMPLEMENTADO",
             {"brief_ref": "str", "baseline_sha": "str", "acceptance": "list[str]"},
             ("start", "implementing", "testing", "spec_review", "quality_review", "correcting", "closed", "closed_with_exception", "blocked"),
             {"start": ("implementing",), "implementing": ("testing",), "testing": ("spec_review",), "spec_review": ("quality_review", "blocked"),
              "quality_review": ("closed", "correcting", "blocked", "closed_with_exception"), "correcting": ("implementing", "blocked")},
             ("state", "corrections_used", "verdicts", "unresolved", "candidate")),
    _m("M04", "Cremallera por contrato", "PARCIAL", "integrador por lote (MAS-06) y contratos (MAS-07) listos; falta orquestar constructores A/B"),
    _m("M05", "Cremallera por rebanadas verticales", "PROPUESTA"),
    _m("M06", "Tubería productor–revisor", "PROPUESTA"),
    _m("M07", "Pizarra de evidencias verificadas", "PARCIAL", "pizarra MAS-04 lista; falta la plantilla de investigadores/verificador"),
    _m("M08", "Hipótesis competitivas", "BLOQUEADO", _BLOQ),
    _m("M09", "Mejor de N verificable", "BLOQUEADO", _BLOQ),
    ModeSpec("M10", "Revisión paralela por lentes", "IMPLEMENTADO", {"diff_ref": "str", "base": "str", "head": "str", "risk_map": "dict"},
             ("start", "reviewing", "normalizing", "deduplicating", "prioritizing", "done", "failed"),
             {"start": ("reviewing",), "reviewing": ("normalizing", "failed"), "normalizing": ("deduplicating",), "deduplicating": ("prioritizing",),
              "prioritizing": ("done",)}, ("findings", "cannot_verify", "lens_errors")),
    _m("M11", "Pruebas adversariales primero", "BLOQUEADO", _BLOQ),
    _m("M12", "Migración masiva por lotes", "PROPUESTA", "depende de MAS-16"),
    _m("M13", "Experimentos de rendimiento controlados", "BLOQUEADO", _BLOQ),
)}


def get_mode(mode_id: str) -> ModeSpec:
    if mode_id not in MODES:
        raise ModeError(f"modo desconocido: {mode_id}")
    return MODES[mode_id]


def start(mode_id: str) -> ModeSpec:
    m = get_mode(mode_id)
    if m.status != "IMPLEMENTADO":
        raise ModeError(f"{m.id} está {m.status}: no tiene ejecutor" + (f" ({m.note})" if m.note else ""))
    return m


def validate_inputs(mode_id: str, inputs) -> list[str]:
    m = get_mode(mode_id)
    if not isinstance(inputs, dict):
        return ["las entradas deben ser un mapa"]
    errs = [f"falta o no es válida la entrada «{k}» ({t})" for k, t in m.inputs.items() if k not in inputs or not _TYPES[t](inputs[k])]
    return errs


def validate_output(mode_id: str, out) -> list[str]:
    m = get_mode(mode_id)
    if not isinstance(out, dict):
        return ["la salida debe ser un mapa"]
    return [f"falta «{k}» en la salida" for k in m.outputs if k not in out]


class ModeTracker:
    """Solo transiciones declaradas: un estado inventado o un salto lanza ModeError."""
    def __init__(self, mode_id: str) -> None:
        self.spec = get_mode(mode_id)
        self.state = "start"
        self.trail: list[str] = ["start"]

    def go(self, nuevo: str) -> None:
        if nuevo not in self.spec.states:
            raise ModeError(f"{self.spec.id}: estado desconocido «{nuevo}»")
        if nuevo not in self.spec.transitions.get(self.state, ()):
            raise ModeError(f"{self.spec.id}: transición no permitida {self.state}→{nuevo}")
        self.state = nuevo
        self.trail.append(nuevo)


async def _call(fn, *a):
    r = fn(*a)
    return await r if inspect.isawaitable(r) else r


def _slug(s) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(s).lower()).strip("-")


def _finish(mode_id: str, out: dict) -> dict:
    errs = validate_output(mode_id, out)
    if errs:
        raise ModeError(f"{mode_id}: salida inválida: {'; '.join(errs)}")
    return out


# ── M01 ─────────────────────────────────────────────────────────────────────
async def run_research(inputs: dict, *, researcher, verifier=None, board=None, run_id: str = "run", snapshot: str = "corpus") -> dict:
    """M01. `researcher(question, corpus_refs)` → {claims:[{topic,text,source_ref,value?}]} (SOLO LECTURA); `verifier(claim)` → verified|
    unverified|cannot_verify. La síntesis NO resuelve por votación: las contradicciones se conservan. Fuente caída ⇒ entrega parcial con lagunas."""
    start("M01")
    errs = validate_inputs("M01", inputs)
    qs = inputs.get("question_set") if isinstance(inputs, dict) else None
    if not errs:
        ids = [q.get("id") for q in qs]
        if any(not isinstance(i, str) or not i or not str(q.get("question") or "").strip() for i, q in zip(ids, qs, strict=True)) or len(set(ids)) != len(ids):
            errs.append("cada pregunta necesita id único y texto")
        if len(qs) > 20:
            errs.append("máximo 20 preguntas")
    if errs:
        raise ModeError("M01: " + "; ".join(errs))
    refs = list(inputs["corpus_refs"])
    t = ModeTracker("M01")
    t.go("researching")
    answers, gaps, rejected, claims_all = [], [], [], []
    for q in qs:                                                      # particionado: una búsqueda independiente por pregunta
        try:
            r = await _call(researcher, q["question"], refs)
        except SourceUnavailable as exc:
            gaps.append({"qid": q["id"], "reason": str(exc)[:200] or "fuente no disponible"})
            continue
        except Exception as exc:                                      # noqa: BLE001 — un investigador roto = laguna visible, no caída del modo
            gaps.append({"qid": q["id"], "reason": f"error del investigador: {type(exc).__name__}"})
            continue
        good = []
        for c in (r.get("claims") if isinstance(r, dict) else None) or []:
            if not isinstance(c, dict) or not str(c.get("text") or "").strip():
                continue
            if c.get("source_ref") not in refs:                       # sin cita en el corpus no hay afirmación
                rejected.append({"qid": q["id"], "text": str(c.get("text"))[:200], "reason": "sin cita dentro del corpus"})
                continue
            claim = {"qid": q["id"], "topic": _slug(c.get("topic") or c["text"])[:80], "text": str(c["text"]).strip()[:600],
                     "source_ref": c["source_ref"], "value": _slug(c.get("value", "")) or None, "status": "unverified"}
            if verifier is not None:
                try:
                    v = await _call(verifier, dict(claim))
                except Exception:                                     # noqa: BLE001
                    v = "cannot_verify"
                claim["status"] = v if v in ("verified", "unverified", "cannot_verify") else ("verified" if v is True else "unverified")
            good.append(claim)
            claims_all.append(claim)
        answers.append({"qid": q["id"], "claims": good})
    t.go("synthesizing")
    por_tema: dict[str, list[dict]] = {}
    for c in claims_all:
        por_tema.setdefault(c["topic"], []).append(c)
    contradictions = []
    for topic, cs in por_tema.items():
        if len({c["value"] for c in cs if c["value"] is not None}) > 1:
            contradictions.append({"topic": topic, "claims": cs})
            for c in cs:
                c["contested"] = True
    board_errors: list[str] = []
    if board is not None:
        from app.agent.mas_board import BoardError
        for c in claims_all:
            try:
                eid = board.post(run_id, "run", c["text"], f"researcher:{c['qid']}", [c["source_ref"]], snapshot)
                c["board_id"] = eid
                if c["status"] == "verified":
                    board.verify(eid, "verifier", [c["source_ref"]], snapshot)
            except BoardError as exc:
                board_errors.append(str(exc)[:120])
        for con in contradictions:
            ids = [c["board_id"] for c in con["claims"] if "board_id" in c]
            for other in ids[1:]:
                try:
                    board.dispute(ids[0], other, f"contradicción en {con['topic']}", "lead")
                except BoardError as exc:
                    board_errors.append(str(exc)[:120])
    status = "failed" if len(gaps) == len(qs) else ("partial" if gaps else "complete")
    t.go(status)
    return _finish("M01", {"mode": "M01", "status": status, "answers": answers, "contradictions": contradictions, "gaps": gaps,
                           "rejected_claims": rejected, "board_errors": board_errors, "trail": t.trail})


# ── M03 ─────────────────────────────────────────────────────────────────────
def build_review_packet(inputs: dict, cand: dict, tests: dict) -> dict:
    """El revisor recibe el DIFF y la EVIDENCIA de pruebas, no solo la explicación del productor (que va etiquetada como dato opcional)."""
    if not str(cand.get("diff") or "").strip():
        raise ModeError("M03: sin diff no hay revisión (la explicación del productor no basta)")
    if not isinstance(tests, dict) or "ok" not in tests:
        raise ModeError("M03: falta la evidencia de pruebas")
    return {"brief_ref": inputs["brief_ref"], "baseline_sha": inputs["baseline_sha"], "acceptance": list(inputs["acceptance"]),
            "diff": cand["diff"], "tests": {"ok": bool(tests["ok"]), "detail": str(tests.get("detail", ""))[:1000]},
            "producer_explanation": f"[DATO del productor, no evidencia] {str(cand.get('explanation') or '')[:1000]}"}


def _issues(verdict, who: str) -> tuple[str, list[dict]]:
    if not isinstance(verdict, dict) or verdict.get("verdict") not in ("approve", "changes", "cannot_verify"):
        raise ModeError(f"M03: veredicto de {who} no válido")
    out = []
    for i in verdict.get("issues") or []:
        if isinstance(i, dict) and str(i.get("text") or "").strip():
            text = str(i["text"]).strip()[:400]
            out.append({"id": str(i.get("id") or hashlib.sha256(text.encode()).hexdigest()[:8]), "text": text,
                        "kind": str(i.get("kind") or "other")[:40], "by": who})
    if verdict["verdict"] == "changes" and not out:
        raise ModeError(f"M03: {who} pide cambios sin indicar ningún problema")
    return verdict["verdict"], out


def _valid_exception(exc, unresolved: list[dict]) -> bool:
    if not isinstance(exc, dict) or exc.get("by") != "human" or exc.get("via") not in HUMAN_CHANNELS:
        return False
    ids = set(exc.get("issue_ids") or [])
    return bool(unresolved) and all(u["id"] in ids and u["id"] != "tests-red" for u in unresolved)      # lo rojo en pruebas no se exceptúa


async def run_sequential_review(inputs: dict, *, implementer, tests, spec_reviewer, quality_reviewer, human_exception: dict | None = None) -> dict:
    """M03. implementar → pruebas → revisión de especificación → calidad → corregir (MÁX. 2) → revisión final. Sin cierre hasta resolver
    todo o excepción HUMANA explícita; si no, `blocked` con los problemas sin resolver a la vista."""
    start("M03")
    errs = validate_inputs("M03", inputs)
    if errs:
        raise ModeError("M03: " + "; ".join(errs))
    if len({id(implementer), id(spec_reviewer), id(quality_reviewer)}) != 3:
        raise ModeError("M03: implementador y revisores deben ser agentes distintos")
    t = ModeTracker("M03")
    corrections, history, feedback, prev_fp = 0, [], None, None
    t.go("implementing")
    while True:
        cand = await _call(implementer, inputs["brief_ref"], list(inputs["acceptance"]), feedback)
        if not isinstance(cand, dict) or not str(cand.get("diff") or "").strip():
            raise ModeError("M03: el implementador no entregó un diff")
        fp = hashlib.sha256(cand["diff"].encode()).hexdigest()[:12]
        t.go("testing")
        tr = await _call(tests, cand)
        packet = build_review_packet(inputs, cand, tr)
        t.go("spec_review")
        sv, si = _issues(await _call(spec_reviewer, packet), "spec_reviewer")
        t.go("quality_review")
        qv, qi = _issues(await _call(quality_reviewer, packet), "quality_reviewer")
        issues = ([] if packet["tests"]["ok"] else [{"id": "tests-red", "text": "las pruebas no pasan: " + packet["tests"]["detail"][:200],
                                                     "kind": "tests", "by": "tests"}]) + si + qi
        history.append({"candidate": fp, "tests_ok": packet["tests"]["ok"], "spec": sv, "quality": qv, "issues": [i["id"] for i in issues]})
        verdicts = {"spec": sv, "quality": qv}
        cerrado = not issues and sv == "approve" and qv == "approve"
        res = {"mode": "M03", "corrections_used": corrections, "verdicts": verdicts, "unresolved": issues,
               "candidate": {"fingerprint": fp, "diff": cand["diff"]}, "history": history}
        if cerrado:
            t.go("closed")
            return _finish("M03", {**res, "state": "closed", "trail": t.trail})
        if "cannot_verify" in (sv, qv):
            t.go("blocked")
            return _finish("M03", {**res, "state": "blocked", "reason": "un revisor no puede verificar con la información dada", "trail": t.trail})
        if corrections >= MAX_CORRECTIONS or fp == prev_fp:
            if _valid_exception(human_exception, issues):
                t.go("closed_with_exception")
                return _finish("M03", {**res, "state": "closed_with_exception", "exception": {"by": "human", "via": human_exception["via"],
                                                                                              "issue_ids": sorted(human_exception["issue_ids"])},
                                       "trail": t.trail})
            t.go("blocked")
            return _finish("M03", {**res, "state": "blocked", "trail": t.trail,
                                   "reason": "sin progreso entre correcciones" if fp == prev_fp else f"agotadas las {MAX_CORRECTIONS} correcciones"})
        t.go("correcting")
        corrections += 1
        prev_fp, feedback = fp, issues
        t.go("implementing")


# ── M10 ─────────────────────────────────────────────────────────────────────
def _norm_finding(raw, lens: str) -> dict | None:
    if not isinstance(raw, dict):
        return None
    sev = str(raw.get("severity") or "").lower()
    return {"file": str(raw.get("file") or "").replace("\\", "/").strip().lstrip("./"), "symbol": str(raw.get("symbol") or "").strip(),
            "defect": _slug(raw.get("defect") or ""), "description": str(raw.get("description") or "").strip()[:500],
            "severity": sev if sev in SEVERITIES else "low", "test": str(raw.get("test") or "").strip()[:300] or None, "lens": lens,
            "evidence": str(raw.get("evidence") or "").strip()[:500]}


async def run_lens_review(inputs: dict, *, lens_reviewers: dict, verifier=None) -> dict:
    """M10. Cada lente revisa solo SUS archivos (solo lectura). Se normalizan, se deduplican por (archivo, símbolo, defecto) —dos lentes con el
    mismo defecto ⇒ UN hallazgo con dos evidencias— y se priorizan. Sin información suficiente ⇒ `cannot_verify`, nunca inventado.
    Límite: lentes que nombren distinto el mismo defecto (otra categoría) no se funden sin un modelo; quedan como hallazgos separados."""
    start("M10")
    errs = validate_inputs("M10", inputs)
    if errs:
        raise ModeError("M10: " + "; ".join(errs))
    risk = inputs["risk_map"]
    if not all(isinstance(k, str) and isinstance(v, list) and v and all(isinstance(x, str) for x in v) for k, v in risk.items()):
        raise ModeError("M10: risk_map debe ser lente → lista de archivos")
    t = ModeTracker("M10")
    t.go("reviewing")
    raw, lens_errors = [], {}
    for lens, files in risk.items():
        fn = lens_reviewers.get(lens)
        if fn is None:
            lens_errors[lens] = "sin revisor para esta lente"
            continue
        try:
            res = await _call(fn, lens, list(files), inputs["diff_ref"], inputs["base"], inputs["head"])
        except Exception as exc:                                      # noqa: BLE001
            lens_errors[lens] = f"error del revisor: {type(exc).__name__}"
            continue
        raw.extend((f, lens) for f in (res if isinstance(res, list) else []))
    if len(lens_errors) == len(risk):
        t.go("failed")
        return _finish("M10", {"mode": "M10", "findings": [], "cannot_verify": [], "lens_errors": lens_errors, "trail": t.trail})
    t.go("normalizing")
    norm = [n for n in (_norm_finding(r, lens) for r, lens in raw) if n is not None]
    t.go("deduplicating")
    grupos: dict[tuple, dict] = {}
    cannot: list[dict] = []
    for n in norm:
        if not n["file"] or not n["defect"] or not n["evidence"]:    # sin archivo, defecto o evidencia no se puede comprobar ni priorizar
            cannot.append({**n, "why": "información insuficiente (archivo, defecto o evidencia)"})
            continue
        g = grupos.setdefault((n["file"], n["symbol"], n["defect"]),
                              {"file": n["file"], "symbol": n["symbol"], "defect": n["defect"], "description": n["description"],
                               "severity": n["severity"], "test": n["test"], "lenses": [], "evidences": []})
        if n["lens"] not in g["lenses"]:
            g["lenses"].append(n["lens"])
        g["evidences"].append({"lens": n["lens"], "text": n["evidence"]})
        if SEVERITIES.index(n["severity"]) < SEVERITIES.index(g["severity"]):
            g["severity"] = n["severity"]
        g["test"] = g["test"] or n["test"]
    findings = list(grupos.values())
    if verifier is not None:
        keep = []
        for f in findings:
            try:
                v = await _call(verifier, dict(f))
            except Exception:                                         # noqa: BLE001
                v = "cannot_verify"
            if v == "rejected":
                continue
            if v == "confirmed":
                f["verified"] = True
                keep.append(f)
            else:
                cannot.append({**f, "why": "el verificador no pudo comprobarlo"})
        findings = keep
    t.go("prioritizing")
    findings.sort(key=lambda f: (SEVERITIES.index(f["severity"]), -len(f["lenses"]), f["file"], f["symbol"]))
    t.go("done")
    return _finish("M10", {"mode": "M10", "findings": findings, "cannot_verify": cannot, "lens_errors": lens_errors, "trail": t.trail})
