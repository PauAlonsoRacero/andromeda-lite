"""skills/from_runs.py — NEW-01: propuestas de skill a partir de procedimientos REPETIDOS y EXITOSOS entre ejecuciones.

Amplía `drafts.py` (borrador de UNA conversación) sin sustituirlo:
  · Solo lee conversaciones que el usuario elige y consiente (`consent=True`); nunca incógnito ni las marcadas
    `learning: false`; una conversación excluida no se abre (ni el chat ni sus eventos).
  · Solo cuentan ejecuciones con resultado comprobable: estado final `done` sin cancelar, todos los pasos sin error, sin
    afirmaciones sin verificar y sin contenido sospechoso (reglas de `skills/scanner.py`, las mismas que al instalar una skill).
    NEW-113: tampoco las de un turno contaminado (evento `taint`: leyó contenido externo o instrucciones inyectadas).
  · REDACTA (no solo rechaza) secretos y datos personales con `share/redact.py` + `providers/sensitivity.py` antes de
    componer nada: lo que sale es «[oculto:tipo]».
  · Detecta el flujo común (subsecuencia de herramientas presente en ≥ MIN_RUNS ejecuciones), separa parámetros (lo que cambia
    entre ejecuciones) de constantes y genera manifiesto, instrucciones, requisitos, herramientas, fuentes y ejemplos de
    activación / no activación, con diff frente a la skill actual del mismo nombre.
  · No hereda autorizaciones: la propuesta no lleva `allowed-tools` (que además solo se muestra) y nace con `andromeda-auto: false`;
    las herramientas denegadas por la política en las ejecuciones de origen no entran en el procedimiento.
Nada se guarda aquí: la propuesta pasa por la evaluación y la aprobación de `skills/trial.py` (NEW-26).
"""
from __future__ import annotations

import difflib
import re
from datetime import datetime

from app.skills import drafts, spec

MIN_RUNS = 2
MAX_RUNS = 200
MAX_STEPS = 40
MAX_FLOWS = 3
MAX_EXAMPLES = 3
IGNORED_TOOLS = frozenset({"update_plan"})
ORIGIN_RUNS = "runs"


# ── privacidad ───────────────────────────────────────────────────────────────────────────────────────────────────
def scrub(text: str) -> tuple[str, dict]:
    """Texto con secretos y datos personales sustituidos por «[oculto:tipo]» y recuento por tipo. Rutas de usuario → «~»."""
    from app.providers import sensitivity
    from app.security import redact
    t = redact.rewrite_paths(str(text or ""))
    spans = [(f.start, f.end, f.kind) for f in redact.find(t)]
    spans += [(f.start, f.end, f.kind) for f in sensitivity.classify(t).findings if f.level >= 2]
    keep: list[tuple[int, int, str]] = []
    for a, b, k in sorted(spans, key=lambda s: (s[0], -(s[1] - s[0]))):
        if b > a and not any(x < b and a < y for x, y, _ in keep):
            keep.append((a, b, k))
    kinds: dict = {}
    for a, b, k in sorted(keep, key=lambda s: -s[0]):
        t = t[:a] + f"[oculto:{k}]" + t[b:]
        kinds[k] = kinds.get(k, 0) + 1
    return t, kinds


def suspicious(text: str) -> list[str]:
    """Reglas de alta gravedad o de prosa del escáner de skills que dispara el texto (vacío = nada que señalar)."""
    from app.skills import scanner
    fs = scanner.scan_file("x", str(text or "").encode("utf-8"), script=True)
    return sorted({f.rule for f in fs if f.severity == "alta" or f.rule.startswith("prose-")})


# ── ejecuciones ──────────────────────────────────────────────────────────────────────────────────────────────────
def _secs(v) -> float | None:
    if isinstance(v, (int, float)):
        return float(v) / 1000 if v > 1e11 else float(v)
    if isinstance(v, str) and v:
        try:
            return _secs(float(v))
        except ValueError:
            pass
        try:
            return datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    return None


def _skill_of(p: dict) -> str:
    return str((p.get("title") if p.get("name") == "router" else p.get("name")) or p.get("title") or "")


def runs_from_events(events: list[dict], conv: str = "") -> list[dict]:
    """Agrupa los eventos por ejecución (`run_id`) con lo comprobable: estado final, pasos correctos, fallos, denegaciones…"""
    runs: dict[str, dict] = {}
    for e in events or []:
        rid = e.get("run_id")
        if not rid:
            continue
        r = runs.setdefault(rid, {"run_id": rid, "conv": conv, "ts": e.get("ts"), "final": None, "cancelled": False, "error": "",
                                  "steps": [], "failed": [], "denied": [], "unverified": 0, "outputs": [], "skills": [], "llm_calls": 0,
                                  "tainted": False})
        p, t = e.get("payload") or {}, e.get("type")
        if t == "state_change":
            st = str(p.get("state") or "")
            if st in ("done", "stopped", "error", "cancelled", "discarded", "context_overflow"):
                r["final"] = st
                r["cancelled"] = r["cancelled"] or bool(p.get("cancelled")) or st == "cancelled"
                if st == "error":
                    r["error"] = str(p.get("error") or "")[:120]
        elif t == "tool_call_finished":
            name = str(p.get("name") or "")
            if not name or name in IGNORED_TOOLS:
                continue
            if p.get("ok"):
                r["steps"].append({"tool": name, "target": str(p.get("target") or "")[:200]})
            else:
                r["failed"].append({"tool": name, "target": str(p.get("target") or "")[:200],
                                    "error": str(p.get("result") or p.get("error") or "")[:300]})
        elif t == "policy_denied":
            r["denied"].append(str(p.get("name") or ""))
        elif t == "claim_unverified":
            r["unverified"] += 1
        elif t == "taint":                                   # NEW-113: el turno leyó contenido externo/instrucciones inyectadas
            r["tainted"] = True
        elif t == "output_created" and p.get("name"):
            r["outputs"].append(str(p["name"])[:120])
        elif t in ("skill_load", "skill_run"):
            s = _skill_of(p)
            if s and s not in r["skills"]:
                r["skills"].append(s)
        elif t == "llm_call":
            r["llm_calls"] += 1
    return sorted(runs.values(), key=lambda r: r["ts"] or 0)


def exclusion(run: dict) -> str | None:
    """Motivo por el que una ejecución NO sirve de ejemplo (None = sirve)."""
    if run.get("final") != "done" or run.get("cancelled"):
        return "not_done"
    if run.get("failed"):
        return "failed_steps"
    if run.get("unverified"):
        return "unverified"
    if run.get("tainted"):
        return "tainted"
    if not run.get("steps"):
        return "no_steps"
    if run.get("suspicious"):
        return "suspicious"
    return None


def _requests(conv: dict) -> list[tuple[float | None, str]]:
    return [(_secs(m.get("timestamp")), str(m.get("content") or "")) for m in (conv.get("messages") or [])
            if m.get("role") == "user" and isinstance(m.get("content"), str) and m.get("content").strip()]


def readable(conv: dict | None) -> str | None:
    """None si se puede leer; si no, el motivo. Incógnito nunca se guarda, pero se comprueba igual por si llega de otra vía."""
    if conv is None:
        return "missing"
    if conv.get("incognito"):
        return "incognito"
    if conv.get("learning") is False:
        return "opted_out"
    return None


def read_conversation(cid: str, *, chat_store, eventlog) -> dict:
    """Lee UNA conversación autorizada: sus ejecuciones con la petición que las originó (redactada) y su motivo de exclusión."""
    conv = chat_store.get(cid) if chat_store is not None else None
    why = readable(conv)
    if why:
        return {"conv": cid, "skipped": why, "runs": [], "title": ""}
    reqs = _requests(conv)
    events = eventlog.events(cid, limit=20000) if eventlog is not None else []
    runs = runs_from_events(events, cid)[-MAX_RUNS:]
    redactions: dict = {}
    for r in runs:
        rts = _secs(r.get("ts"))
        prev = [txt for ts, txt in reqs if ts is not None and rts is not None and ts <= rts + 5]
        raw = (prev[-1] if prev else (reqs[0][1] if reqs else ""))[:600]
        r["request"], k = scrub(" ".join(raw.split()))
        r["suspicious"] = suspicious(raw + "\n" + r["request"] + "\n" + "\n".join(s["target"] for s in r["steps"]))
        for s in r["steps"]:
            s["target"], k2 = scrub(s["target"])
            for kk, n in k2.items():
                redactions[kk] = redactions.get(kk, 0) + n
        for kk, n in k.items():
            redactions[kk] = redactions.get(kk, 0) + n
        r["excluded"] = exclusion(r)
    title, _ = scrub(str(conv.get("title") or ""))
    return {"conv": cid, "skipped": None, "runs": runs, "title": title[:120], "redactions": redactions}


def collect(conversations: list[str], *, chat_store, eventlog, consent, excluded=()) -> dict:
    """Lee SOLO las conversaciones elegidas y consentidas. Las excluidas no se abren."""
    if consent is not True:
        raise PermissionError("consent")
    out = {"read": [], "skipped": [], "runs": [], "redactions": {}}
    excl = set(excluded or ())
    for cid in list(dict.fromkeys(str(c)[:128] for c in conversations or [] if c))[:50]:
        if cid in excl:
            out["skipped"].append({"conv": cid, "reason": "excluded"})
            continue
        r = read_conversation(cid, chat_store=chat_store, eventlog=eventlog)
        if r["skipped"]:
            out["skipped"].append({"conv": cid, "reason": r["skipped"]})
            continue
        out["read"].append(cid)
        out["runs"] += r["runs"]
        for k, n in (r.get("redactions") or {}).items():
            out["redactions"][k] = out["redactions"].get(k, 0) + n
    return out


# ── flujo común ──────────────────────────────────────────────────────────────────────────────────────────────────
def _seq(run: dict) -> list[str]:
    out: list[str] = []
    for s in run["steps"][:MAX_STEPS]:
        if not out or out[-1] != s["tool"]:
            out.append(s["tool"])
    return out


def _lcs(a: list[str], b: list[str]) -> list[str]:
    m, n = len(a), len(b)
    dp = [[0] * (n + 1) for _ in range(m + 1)]
    for i in range(m - 1, -1, -1):
        for j in range(n - 1, -1, -1):
            dp[i][j] = dp[i + 1][j + 1] + 1 if a[i] == b[j] else max(dp[i + 1][j], dp[i][j + 1])
    out, i, j = [], 0, 0
    while i < m and j < n:
        if a[i] == b[j]:
            out.append(a[i]); i += 1; j += 1
        elif dp[i + 1][j] >= dp[i][j + 1]:
            i += 1
        else:
            j += 1
    return out


def _match(pattern: list[str], run: dict) -> list[int] | None:
    """Índices (en run['steps']) donde encaja cada paso del patrón, en orden; None si no encaja."""
    idx, k = [], 0
    for i, s in enumerate(run["steps"][:MAX_STEPS]):
        if k < len(pattern) and s["tool"] == pattern[k]:
            idx.append(i); k += 1
    return idx if k == len(pattern) else None


def find_flows(runs: list[dict], *, min_runs: int = MIN_RUNS, max_flows: int = MAX_FLOWS) -> list[dict]:
    """Flujos repetidos entre ejecuciones válidas: [{pattern, runs}] del más apoyado al menos."""
    pool = [r for r in runs if not r.get("excluded")]
    flows: list[dict] = []
    while len(pool) >= min_runs and len(flows) < max_flows:
        best: tuple | None = None
        seqs = [_seq(r) for r in pool]
        for i in range(len(pool)):
            for j in range(i + 1, len(pool)):
                p = _lcs(seqs[i], seqs[j])
                if len(p) < 2:
                    continue
                sup = [r for r in pool if _match(p, r) is not None]
                key = (len(sup), len(p))
                if best is None or key > best[0]:
                    best = (key, p, sup)
        if best is None or best[0][0] < min_runs:
            break
        flows.append({"pattern": best[1], "runs": best[2]})
        ids = {r["run_id"] for r in best[2]}
        pool = [r for r in pool if r["run_id"] not in ids]
    return flows


def _param_name(values: list[str], used: set[str]) -> str:
    v = next((x for x in values if x), "")
    base = "url" if "://" in v else ("archivo" if ("/" in v or re.search(r"\.[A-Za-z0-9]{1,5}$", v)) else "valor")
    name, n = base, 2
    while name in used:
        name, n = f"{base}_{n}", n + 1
    used.add(name)
    return name


def _steps_and_params(flow: dict) -> tuple[list[dict], list[dict]]:
    steps, params, used = [], [], set()
    matches = [(r, _match(flow["pattern"], r)) for r in flow["runs"]]
    for k, tool in enumerate(flow["pattern"]):
        vals = [r["steps"][m[k]]["target"] for r, m in matches if m]
        uniq = list(dict.fromkeys(v for v in vals))
        if not any(uniq):
            steps.append({"tool": tool, "kind": "none", "value": ""})
        elif len(uniq) == 1 and not re.search(r"(?:^|\s)(?:/|~|[A-Za-z]:\\)", uniq[0]):
            steps.append({"tool": tool, "kind": "constant", "value": uniq[0]})
        else:
            name = _param_name(uniq, used)
            params.append({"name": name, "examples": [u for u in uniq if u][:3], "tool": tool})
            steps.append({"tool": tool, "kind": "param", "value": name})
    return steps, params


def _unabs(s: str) -> str:
    """Una skill se comparte: las rutas de este equipo se quedan en «…/nombre» (la validación rechaza rutas absolutas)."""
    for rx in (drafts._ABS_UNIX, drafts._ABS_WIN, drafts._ABS_HOME):
        s = rx.sub(lambda m: "…/" + re.split(r"[\\/]", m.group(0).rstrip("/\\"))[-1], s)
    return s


def _q(s: str) -> str:
    return "«" + _unabs(s).replace("«", "").replace("»", "")[:160] + "»"


def independent(runs: list[dict]) -> int:
    """NEW-113: ocurrencias INDEPENDIENTES = sesiones (conversaciones) distintas. Dos ejecuciones de la misma sesión cuentan una."""
    return len({str(r.get("conv") or "") for r in runs})


def evidence(flow: dict) -> list[dict]:
    """NEW-113: cita de cada ocurrencia: sesión, ejecución y pasos (índice en la ejecución) donde encaja el procedimiento."""
    out = []
    for r in flow["runs"][:10]:
        m = _match(flow["pattern"], r) or []
        out.append({"conv": r.get("conv") or "", "run_id": r["run_id"], "steps": m})
    return out


def build_proposal(flow: dict, *, all_runs: list[dict], name: str = "", known_tools: set[str] | None = None,
                   current_text: str | None = None) -> dict:
    """Manifiesto + cuerpo con las secciones que exige `drafts.validate_draft`, ejemplos, fuentes, comparación y diff."""
    steps, params = _steps_and_params(flow)
    denied = sorted({d for r in flow["runs"] for d in r.get("denied") or [] if d})
    unknown = sorted({s["tool"] for s in steps if known_tools is not None and s["tool"] not in known_tools})
    steps = [s for s in steps if s["tool"] not in denied and s["tool"] not in unknown]
    tools = list(dict.fromkeys(s["tool"] for s in steps))
    act = list(dict.fromkeys(r["request"] for r in flow["runs"] if r.get("request")))[:MAX_EXAMPLES]
    ids = {r["run_id"] for r in flow["runs"]}
    non = list(dict.fromkeys(r["request"] for r in all_runs if r["run_id"] not in ids and r.get("request")
                             and r["request"] not in act and not r.get("suspicious")))[:2]
    slug = spec.slugify(name) or spec.slugify("flujo-" + "-".join(t.replace("_", "-") for t in tools[:3])) or "flujo-repetido"
    lines = []
    for i, s in enumerate(steps, 1):
        tail = {"constant": f" sobre {_q(s['value'])}", "param": f" sobre {{{s['value']}}}", "none": ""}[s["kind"]]
        lines.append(f"{i}. `{s['tool']}`{tail}")
    outs = list(dict.fromkeys(o for r in flow["runs"] for o in r.get("outputs") or []))[:3]
    n = len(flow["runs"])
    body = ("## Cuándo usar\n" + ("Peticiones como:\n" + "\n".join(f"- {_q(a)}" for a in act) if act else "Cuando se repite este procedimiento.")
            + "\n\nNo usar para:\n" + ("\n".join(f"- {_q(x)}" for x in non) if non else "- peticiones que no necesiten " + ", ".join(f"`{t}`" for t in tools[:3]))
            + "\n\n## Parámetros\n" + ("\n".join(f"- `{{{p['name']}}}`: cambia entre ejecuciones (p. ej. " + ", ".join(_q(e) for e in p["examples"]) + ")"
                                         for p in params) or "- ninguno: los pasos fueron iguales en todas las ejecuciones")
            + "\n\n## Procedimiento\n" + "\n".join(lines)
            + "\n\n## Requisitos\nHerramientas: " + ", ".join(f"`{t}`" for t in tools) + ". La skill no concede permisos: cada herramienta "
            "con riesgo vuelve a pedir aprobación como siempre."
            + ("\nNo incluidas (denegadas o inexistentes en las ejecuciones de origen): " + ", ".join(_q(t) for t in denied + unknown) if denied or unknown else "")
            + f"\n\n## Errores comunes\nNo constan errores en las {n} ejecuciones de origen (solo se usan las que terminaron bien). Añade los que conozcas."
            + "\n\n## Verificación\n" + ("Debe existir la salida " + ", ".join(_q(o) for o in outs) + " y cada paso terminar sin error." if outs
                                         else "Cada paso debe terminar sin error, como en las ejecuciones de origen; revisa el resultado antes de darlo por bueno.")
            + "\n\n## Fuentes\n" + "\n".join(f"- conversación `{r['conv'][:40]}`, ejecución `{r['run_id'][:40]}`" for r in flow["runs"][:10]) + "\n")
    desc = (f"Procedimiento repetido en {n} ejecuciones correctas (" + " → ".join(tools[:6]) + ")."
            + (" Para peticiones como: " + _unabs(act[0]) if act else ""))
    desc = " ".join(desc.split())[:spec.MAX_DESC]
    avg_calls = sum(len(r["steps"]) for r in flow["runs"]) / max(n, 1)
    avg_llm = sum(r.get("llm_calls", 0) for r in flow["runs"]) / max(n, 1)
    full = f"name: {slug}\ndescription: {desc}\n---\n{body}"
    diff = "\n".join(difflib.unified_diff((current_text or "").splitlines(), full.splitlines(), "actual", "propuesta", lineterm=""))
    return {"kind": "new", "name": slug, "description": desc, "body": body, "tools": tools, "denied_tools": denied, "unknown_tools": unknown,
            "params": params, "steps": steps, "pattern": flow["pattern"], "activation": act, "non_activation": non,
            "sources": [{"conv": r["conv"], "run_id": r["run_id"]} for r in flow["runs"]], "support": n,
            "independent": independent(flow["runs"]), "evidence": evidence(flow),
            "manifest": {"name": slug, "description": desc, "metadata": {drafts.ORIGIN_KEY: ORIGIN_RUNS, drafts.AUTO_KEY: "false"}},
            "inherits_approvals": False,
            "comparison": {"kind": "estimated", "without_skill": {"tool_calls": round(avg_calls, 1), "llm_calls": round(avg_llm, 1)},
                           "with_skill": {"tool_calls": len(steps)}},
            "diff": diff, "replaces_existing": current_text is not None}


def propose(runs: list[dict], *, name: str = "", known_tools: set[str] | None = None, current=None, max_flows: int = MAX_FLOWS) -> list[dict]:
    """Propuestas (sin guardar nada) para los flujos repetidos. `current(name) -> texto|None` da la skill actual para el diff."""
    out = []
    for i, fl in enumerate(find_flows(runs, max_flows=max_flows)):
        p = build_proposal(fl, all_runs=runs, name=(name if i == 0 else ""), known_tools=known_tools)
        txt = current(p["name"]) if current else None
        if txt is not None:
            p = build_proposal(fl, all_runs=runs, name=p["name"], known_tools=known_tools, current_text=txt)
        out.append(p)
    return out
