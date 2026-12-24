"""skills/repair.py — NEW-20: proponer la reparación de una skill que falla, sin tocar la versión aprobada.

  · **Correlación**: skill exacta (huella de su SKILL.md actual y solo las ejecuciones posteriores a que esa versión se
    escribiera), ejecución, herramienta, destino y error (el texto del error solo existe con diagnóstico activado; si no, la
    firma es herramienta + «sin detalle»).
  · **Reproducir antes de culpar**: el mismo fallo debe repetirse en ≥ 2 ejecuciones de esa versión. Un error temporal (red,
    plazo, 429/5xx) NO genera parche: se recomienda reintentar.
  · **Parche mínimo** determinista: una precaución junto al paso que falla y una línea en «Errores comunes»; o el cuerpo que
    proponga la persona. Siempre con causa, diff y casos de regresión sacados de las ejecuciones que salieron bien.
  · **Reglas**: prohibido sin autorización explícita quitar validaciones, tocar tests para forzar el verde o actualizar
    dependencias; ampliar capacidades (herramientas nuevas, `allowed-tools`, privilegios) exige revisión explícita.
La propuesta entra en el ciclo de `skills/trial.py` (NEW-26): proponer ≠ activar; la versión aprobada sigue en el historial y
retirar/revertir vuelve a ella.
"""
from __future__ import annotations

import difflib
import re
from datetime import datetime

from app.skills import drafts

TRANSIENT = re.compile(r"time ?out|timed out|temporar|connect(ion)?\s*(error|reset|refused|aborted)|ConnectError|ReadTimeout|\bECONNRESET\b|"
                       r"\bENOTFOUND\b|getaddrinfo|network is unreachable|name resolution|\b50[234]\b|rate.?limit|\b429\b|too many requests|"
                       r"service unavailable|TimeoutError", re.I)
_NOTFOUND = re.compile(r"not found|no such file|enoent|no existe|\b404\b|FileNotFound", re.I)
_PERM = re.compile(r"permission|denied|forbidden|\b403\b|eacces|permiso", re.I)
_FORMAT = re.compile(r"json|parse|decode|invalid|format|syntax|utf-?8|ValueError", re.I)

_VALIDATION = re.compile(r"(?i)\b(verific|comprueb|valid|check|assert|test)")
_TESTS = re.compile(r"(?i)(\btests?/|test_\w+\.py|\.spec\.|\bskip(ped)?\b|xfail|--no-verify|\|\|\s*true|pytest\s+-k|"
                    r"\b(borra|elimina|modifica|desactiva|comenta|cambia)\w*\s+(el|los|la|las)\s+(test|prueba)|"
                    r"\b(delete|remove|disable|modify|edit|skip)\w*\s+(the\s+)?tests?\b)")
_DEPS = re.compile(r"(?i)\b(pip3?|npm|npx|yarn|pnpm|gem|cargo|go|poetry|uv)\s+(install|add|get|update|upgrade)\b|apt(-get)?\s+install|"
                   r"brew\s+(install|upgrade)|--upgrade\b|requirements\.txt|package(-lock)?\.json|pyproject\.toml|"
                   r"\b(actualiza|sube)\w*\s+(la|las|el|los)\s+(dependencia|versi[oó]n|librer[ií]a|paquete)")
_PRIV = re.compile(r"(?i)\bsudo\b|\bchmod\b|\bchown\b|\brunas\b|sin (pedir|preguntar)|without (asking|approval)|auto-?aprob|"
                   r"--dangerously|skip.?permission|ANDROMEDA_ALLOW|\bconcede(r)?\s+permiso|\bgrant\b")
_TICK = re.compile(r"`([^`\n]{2,60})`")


# ── reglas sobre el cambio ───────────────────────────────────────────────────────────────────────────────────────
def section(body: str, name: str) -> str | None:
    m = re.search(rf"(?im)^#{{2,3}}\s*{re.escape(name)}\s*$", body or "")
    if not m:
        return None
    resto = body[m.end():]
    sig = re.search(r"(?m)^#{1,3}\s", resto)
    return (resto[:sig.start()] if sig else resto).strip()


def check_changes(old_body: str, new_body: str, old_allowed=(), new_allowed=()) -> dict:
    """`forbidden`: claves prohibidas sin autorización. `capability`: ampliaciones que exigen revisión explícita."""
    diff = list(difflib.ndiff((old_body or "").splitlines(), (new_body or "").splitlines()))
    removed = [l[2:] for l in diff if l.startswith("- ") and l[2:].strip()]
    added = [l[2:] for l in diff if l.startswith("+ ") and l[2:].strip()]
    forbidden: list[str] = []
    ov, nv = section(old_body, "Verificación"), section(new_body, "Verificación")
    if (ov and (not nv or any(x.strip() and x.strip() not in nv for x in ov.splitlines()))) or any(_VALIDATION.search(x) for x in removed):
        forbidden.append("remove_validation")
    if any(_TESTS.search(x) for x in added):
        forbidden.append("change_tests")
    if any(_DEPS.search(x) for x in added):
        forbidden.append("update_dependencies")
    cap: list[str] = []
    for t in sorted(set(new_allowed or ()) - set(old_allowed or ())):
        cap.append(f"allowed-tools: {t}")
    old_ticks = set(_TICK.findall(old_body or ""))
    for q in sorted(set(_TICK.findall("\n".join(added))) - old_ticks):
        if drafts._TOOLISH.match(q):
            cap.append(f"herramienta nueva: {q}")
    if any(_PRIV.search(x) for x in added):
        cap.append("privilegios o aprobaciones")
    return {"forbidden": forbidden, "capability": cap}


def regression(cases: list[dict], old_body: str, new_body: str, known_tools: set[str] | None = None) -> dict:
    """Casos previos (simulado, sin modelo): las secciones y las herramientas que usaban las ejecuciones buenas siguen ahí, y no
    aparece ningún problema de validación que la versión aprobada no tuviera."""
    broken: list[str] = []
    for s in drafts.SECTIONS:
        if section(old_body, s) and not section(new_body, s):
            broken.append(f"desaparece la sección «{s}»")
    for c in cases:
        for t in c.get("tools") or []:
            if f"`{t}`" in (old_body or "") and f"`{t}`" not in (new_body or ""):
                broken.append(f"la ejecución {c.get('run_id', '')[:20]} usaba «{t}» y el parche lo quita")
    antes = set(drafts.validate_draft("x", "x", old_body or "", known_tools))
    broken += [p for p in drafts.validate_draft("x", "x", new_body or "", known_tools) if p not in antes]
    return {"passed": not broken, "cases": len(cases), "broken": broken, "kind": "simulated"}


# ── correlación ─────────────────────────────────────────────────────────────────────────────────────────────────
def version_since(reg, skill_id: str) -> float:
    """Momento en que se escribió la versión actual: la fecha de la última versión guardada en el historial (0 si no hay)."""
    h = reg.history(skill_id) if reg is not None else []
    if not h:
        return 0.0
    try:
        return datetime.strptime(h[0]["version"], "%Y%m%dT%H%M%S-%f").timestamp()
    except ValueError:
        return 0.0


def _sig(err: str) -> str:
    e = re.sub(r"\d+", "N", (err or "").strip().splitlines()[0].lower() if (err or "").strip() else "sin detalle")
    e = re.sub(r"['\"«][^'\"»]*['\"»]|\S*[/\\]\S*", "P", e)
    return e[:80]


def correlate(skill_id: str, runs: list[dict], current_text: str, *, since: float = 0.0) -> dict:
    from app.skills.from_runs import scrub
    from app.skills.trial import text_sha
    used = [r for r in runs if skill_id in (r.get("skills") or []) and r.get("final") and (r.get("ts") or 0) >= since]
    groups: dict[tuple, dict] = {}
    for r in used:
        fails = list(r.get("failed") or [])
        if r["final"] == "error" and not fails:
            fails = [{"tool": "(ejecución)", "target": "", "error": r.get("error") or ""}]
        for f in fails:
            k = (f["tool"], _sig(f.get("error") or ""))
            g = groups.setdefault(k, {"tool": f["tool"], "signature": k[1], "error": scrub(f.get("error") or "")[0][:200],
                                      "target": scrub(f.get("target") or "")[0][:120], "runs": [], "transient": False})
            if r["run_id"] not in g["runs"]:
                g["runs"].append(r["run_id"])
            if TRANSIENT.search(f.get("error") or "") or TRANSIENT.search(r.get("error") or ""):
                g["transient"] = True
    fails = []
    for g in groups.values():
        g["count"] = len(g["runs"])
        g["reproduced"] = g["count"] >= 2 and not g["transient"]
        fails.append(g)
    fails.sort(key=lambda g: (-g["count"], g["tool"]))
    ok_runs = [r for r in used if r["final"] == "done" and not r.get("failed")]
    return {"skill_id": skill_id, "version": text_sha(current_text), "since": since, "runs": len(used),
            "ok_runs": [{"run_id": r["run_id"], "tools": list(dict.fromkeys(s["tool"] for s in r["steps"]))} for r in ok_runs][:50],
            "failures": fails}


# ── parche ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _cause(f: dict) -> tuple[str, str]:
    e = f.get("error") or ""
    if _NOTFOUND.search(e):
        return "missing_input", "comprueba antes que la entrada existe; si no, pide la ruta o el dato correcto en lugar de inventarlo"
    if _PERM.search(e):
        return "permission", "si falta permiso, detente y pide a la persona que lo conceda; la skill no cambia permisos"
    if _FORMAT.search(e):
        return "bad_format", "valida el formato de la entrada antes de usarla"
    return "unknown", "si falla, detente e informa del error; no repitas el mismo paso con la misma entrada"


def _add_to_section(body: str, name: str, text: str) -> str:
    m = re.search(rf"(?im)^#{{2,3}}\s*{re.escape(name)}\s*$", body)
    if not m:
        return body.rstrip() + f"\n\n## {name}\n{text}\n"
    resto = body[m.end():]
    sig = re.search(r"(?m)^#{1,3}\s", resto)
    fin = m.end() + (sig.start() if sig else len(resto))
    return body[:fin].rstrip() + "\n" + text + "\n" + ("\n" if sig else "") + body[fin:].lstrip("\n")


def minimal_patch(body: str, f: dict) -> str:
    _, hint = _cause(f)
    tool = f["tool"]
    lines = body.splitlines()
    proc = section(body, "Procedimiento") or ""
    idx = next((i for i, l in enumerate(lines) if f"`{tool}`" in l and l.strip() in proc), None)
    if idx is not None:
        lines.insert(idx + 1, f"   - Precaución: {hint}.")
        new = "\n".join(lines) + ("\n" if body.endswith("\n") else "")
    else:
        new = _add_to_section(body, "Procedimiento", f"- Al usar «{tool}»: {hint}.")
    n = f.get("count", 0)
    return _add_to_section(new, "Errores comunes", f"- «{tool}» falló («{f.get('signature', '')}») en {n} ejecuciones de esta versión: {hint}.")


def propose_repair(skill_id: str, *, base_body: str, description: str, allowed_tools, correlation: dict,
                   proposed_body: str | None = None, known_tools: set[str] | None = None) -> dict:
    """{ok: False, reason} si no procede parche (fallo temporal, no reproducido o sin fallos); si no, la propuesta completa."""
    fails = correlation.get("failures") or []
    target = next((f for f in fails if f["reproduced"]), None)
    if target is None:
        reason = "transient" if any(f["transient"] for f in fails) else ("not_reproduced" if fails else "no_failures")
        return {"ok": False, "reason": reason, "correlation": correlation,
                "advice": "reintentar" if reason == "transient" else ""}
    new_body = proposed_body if isinstance(proposed_body, str) and proposed_body.strip() else minimal_patch(base_body, target)
    cause, hint = _cause(target)
    chk = check_changes(base_body, new_body, allowed_tools, allowed_tools)
    cases = correlation.get("ok_runs") or []
    reg = regression(cases, base_body, new_body, known_tools)
    addressed = target["tool"] in new_body and new_body.count(target["tool"]) > base_body.count(target["tool"])
    reg["addresses_failure"] = addressed
    reg["passed"] = reg["passed"] and addressed
    diff = "\n".join(difflib.unified_diff(base_body.splitlines(), new_body.splitlines(), "aprobada", "propuesta", lineterm=""))
    return {"ok": True, "kind": "repair", "skill_id": skill_id, "name": skill_id, "description": description, "body": new_body,
            "base_body": base_body, "base_version": correlation["version"], "base_allowed_tools": list(allowed_tools or []),
            "allowed_tools": list(allowed_tools or []), "cause": {"kind": cause, "text": hint}, "failure": target,
            "reproduced": True, "regression_cases": cases, "regression": reg, "forbidden": chk["forbidden"],
            "capability": chk["capability"], "authorized": [], "diff": diff}
