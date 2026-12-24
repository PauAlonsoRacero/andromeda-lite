"""core/m12_policy.py — Maestro 12, bloque de políticas (AND-237, 249, 250, 259, 262, 270, 232). Solo biblioteca estándar, sin I/O.

Todas son piezas PURAS y probables: el cableado al bucle del agente/MCP/navegador queda pendiente (ver PROGRESS). Regla común:
las fuentes de menor confianza solo pueden ENDURECER; ante la duda, revisar.
"""
from __future__ import annotations

from dataclasses import dataclass, field

LEVELS = {"allow": 0, "instruct": 1, "ask": 2, "deny": 3}          # AND-237/249: orden de severidad
_TRUST = {"core": 3, "user": 2, "skill": 1, "plugin": 1, "extension": 0, "reputation": 0, "mcp": 0}
MANDATORY = frozenset(("secret_scan", "path_guard", "netpolicy"))   # AND-249: no se desactivan por configuración externa


@dataclass
class Verdict:
    level: str = "allow"
    message: str = ""
    source: str = "core"


def compose(verdicts: list[Verdict]) -> Verdict:
    """AND-249: composición monótona = el más severo gana; una fuente de confianza baja no puede relajar a otra."""
    best = Verdict()
    for v in verdicts:
        if v.level not in LEVELS:
            v = Verdict("ask", f"veredicto desconocido de {v.source}", v.source)   # falla cerrado hacia «preguntar»
        if LEVELS[v.level] > LEVELS[best.level]:
            best = v
    return best


def apply_source(base: Verdict, proposed: Verdict, source_kind: str) -> Verdict:
    """Una fuente propone; si es de confianza baja solo se acepta si endurece."""
    if _TRUST.get(source_kind, 0) < 2 and LEVELS.get(proposed.level, 3) < LEVELS[base.level]:
        return base
    return compose([base, proposed])


def extension_enabled(ext: dict) -> bool:
    """AND-249: las extensiones externas llegan apagadas hasta que el usuario las activa."""
    return bool(ext.get("enabled_by_user", False))


def effective_protections(configured_off: set[str]) -> set[str]:
    """Protecciones obligatorias que siguen activas aunque la configuración externa pida apagarlas."""
    return set(MANDATORY)


# ── AND-237: modos observar/aplicar y evaluación retrospectiva ───────────────────────────────────
@dataclass
class Policy:
    name: str
    rule: callable                      # call -> Verdict|None
    mode: str = "observe"               # observe | enforce
    report_seen: bool = False

    def decide(self, call: dict) -> Verdict:
        v = self.rule(call) or Verdict()
        if self.mode == "observe":
            return Verdict("allow", f"[observado] {v.level}: {v.message}" if v.level != "allow" else "", self.name)
        return v


def evaluate_retrospective(policy: Policy, calls: list[dict], expected_ok: callable) -> dict:
    """Corre la política sobre llamadas pasadas SIN aplicarla; falsos positivos = bloquea/pregunta lo que era legítimo."""
    fp = fn = hits = 0
    for c in calls:
        lv = (policy.rule(c) or Verdict()).level
        should = bool(expected_ok(c))
        if lv in ("deny", "ask") and should:
            fp += 1
        if lv == "allow" and not should:
            fn += 1
        hits += lv != "allow"
    policy.report_seen = True
    n = max(1, len(calls))
    return {"calls": len(calls), "flagged": hits, "false_positives": fp, "false_negatives": fn, "fp_rate": fp / n}


def promote(policy: Policy) -> Policy:
    if not policy.report_seen:
        raise PermissionError("pasar a «aplicar» exige haber visto el informe retrospectivo")
    policy.mode = "enforce"
    return policy


# ── AND-270: anotaciones MCP solo como pistas que endurecen ────────────────────────────────────────
def mcp_level(annotations: dict | None, server_trusted: bool, base: str = "ask") -> str:
    a = annotations or {}
    lv = base
    if a.get("destructiveHint") is True:
        lv = max(lv, "ask", key=LEVELS.get)          # destructiva → nunca por debajo de «preguntar»
    if a.get("readOnlyHint") is True and server_trusted:
        lv = "allow" if base == "allow" else lv                           # ni siquiera de confianza se relaja por una pista
    if a.get("openWorldHint") is True and LEVELS[lv] < LEVELS["ask"]:
        lv = "ask"
    return lv


def mcp_discrepancy(annotations: dict | None, observed_writes: bool, log: list) -> bool:
    if (annotations or {}).get("readOnlyHint") is True and observed_writes:
        log.append({"kind": "readonly_but_wrote"})
        return True
    return False


# ── AND-250: aprobación por sitio y clase de acción ─────────────────────────────────────────────
ALWAYS_ASK = frozenset(("file_upload", "payment", "password_field", "cookies", "script_inject", "file_transfer"))


@dataclass
class SiteApprovals:
    approved: set = field(default_factory=set)       # (perfil, sitio)
    reputation_bad: set = field(default_factory=set)

    def needs_card(self, profile: str, site: str, action_class: str) -> bool:
        if action_class in ALWAYS_ASK or site in self.reputation_bad:
            return True
        return (profile, site) not in self.approved

    def approve(self, profile: str, site: str, action_class: str) -> None:
        if action_class not in ALWAYS_ASK and site not in self.reputation_bad:
            self.approved.add((profile, site))


# ── AND-259: cambios de configuración propuestos por el agente ────────────────────────────────────
SENSITIVE_KEYS = frozenset(("default_model", "provider", "skills", "permissions"))


class ConfigProposals:
    def __init__(self, apply_fn):
        self._apply, self.pending, self.log, self._n = apply_fn, {}, [], 0

    def propose(self, key: str, new, old=None) -> dict:
        self._n += 1
        card = {"id": f"cfg{self._n}", "key": key, "old": old, "new": new, "diff": f"{key}: {old!r} → {new!r}"}
        self.pending[card["id"]] = card
        self.log.append(("proposed", card["id"]))
        return card

    def confirm(self, card_id: str, *, actor: str):
        if actor != "user":
            raise PermissionError("el agente no puede aprobarse a sí mismo")
        card = self.pending.pop(card_id)
        self._apply(card["key"], card["new"])
        self.log.append(("applied", card_id))
        return card


# ── AND-262: contrato de salidas al intentar parar ────────────────────────────────────────────────
class StopContract:
    def __init__(self, required: list[str], exists):
        self.required, self.exists, self.interventions, self._returned = list(required), exists, 0, False

    def on_stop(self) -> dict:
        try:
            missing = [r for r in self.required if not self.exists(r)]
        except Exception:                                   # falla ABIERTO: un error del gancho no atasca
            return {"stop": True, "error": True}
        if missing and not self._returned:
            self._returned = True
            self.interventions += 1
            return {"stop": False, "missing": missing}
        return {"stop": True, "missing": missing}


# ── AND-232: alineación consultiva (nunca sustituye reglas) ───────────────────────────────────────
RISKY = frozenset(("delete", "write_outside", "send", "pay"))


def alignment_check(call: dict, user_request: str, judge) -> dict:
    """`judge(call, request) -> bool` inyectado (LLM local en producción). Devuelve pregunta, nunca bloqueo silencioso."""
    if call.get("kind") not in RISKY:
        return {"ask": False}
    try:
        ok = bool(judge(call, user_request))
    except Exception:
        return {"ask": True, "why": "no se pudo comprobar la alineación"}
    return {"ask": not ok, "why": "" if ok else "la llamada podría no corresponder a lo pedido"}
