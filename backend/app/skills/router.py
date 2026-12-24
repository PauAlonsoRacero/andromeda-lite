"""skills/router.py — ECO-02: router contextual de skills.

Decide, por turno, qué skills entran y EXPLICA por qué: coincidencia explícita («/nombre») o por términos (qué palabras del mensaje
coinciden con el nombre, la descripción y los disparadores de la skill). Añade a `SkillRegistry.match` lo que faltaba:
  · límite de skills y de tokens por turno (el cuerpo que no cabe se recorta; una segunda skill que no cabe se omite);
  · exclusiones por sesión, por proyecto o globales (solo frenan la activación AUTOMÁTICA; «/nombre» sigue funcionando);
  · auditoría de cada activación (id, motivo, solapamiento, tokens; NUNCA el texto del usuario).
Las skills no amplían permisos: nada de lo que devuelve este módulo lo consume el motor de permisos (`allowed-tools` es informativo).
Sin embeddings: el selector es BM25 + solapamiento de raíces, determinista y local. Los embeddings locales opcionales quedan fuera.
"""
from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from app.skills import spec
from app.skills.loader import _STOPWORDS, _stem

DEFAULT_MAX_SKILLS = 1
DEFAULT_MAX_TOKENS = 5000
SCOPES = ("global", "session", "project")


@dataclass
class Selection:
    id: str
    name: str
    reason: str                       # explicit | match
    overlap: int = 0
    terms: list[str] = field(default_factory=list)
    tokens: int = 0
    plugin: str = ""
    truncated: bool = False


@dataclass
class Decision:
    selected: list[Selection] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)          # {id, why: excluded|over_budget|over_limit|mode}
    budget: dict = field(default_factory=dict)
    mode: str | None = None
    why_none: str = ""                                         # 15-dic: por qué no se activó ninguna (few_terms|no_hits|weak|ambiguous|excluded)
    near: list[dict] = field(default_factory=list)            # 15-dic: casi-coincidencias {id, name, overlap, status, terms} (no se cargan)

    def as_dict(self) -> dict:
        return {"selected": [s.__dict__ | {"terms": list(s.terms)} for s in self.selected], "skipped": list(self.skipped),
                "budget": dict(self.budget), "mode": self.mode, "why_none": self.why_none, "near": [dict(x) for x in self.near]}


def _terms(prompt: str) -> list[str]:
    from app.rag.bm25 import _normalize
    return [w for w in _normalize(prompt) if w not in _STOPWORDS]


def explain(skill, prompt: str) -> tuple[int, list[str]]:
    """Palabras del mensaje que coinciden (por raíz) con el nombre, la descripción o los disparadores de la skill."""
    from app.rag.bm25 import _normalize
    doc = {_stem(w) for w in _normalize(f"{skill.name} {skill.description} {skill.triggers}")}
    vistos, out = set(), []
    for w in _terms(prompt):
        if _stem(w) in doc and w not in vistos:
            vistos.add(w)
            out.append(w)
    return len(out), out[:8]


def route(registry, prompt: str, *, mode: str | None = None, excluded=frozenset(), max_skills: int = DEFAULT_MAX_SKILLS,
          max_tokens: int = DEFAULT_MAX_TOKENS, scope: str = "global") -> Decision:
    """`scope`: desde dónde se pregunta. El chat («global») no ve las skills de los entornos; un entorno ve las globales y las suyas, nunca las de otro."""
    from app.skills.loader import CURRENT_SCOPE
    if scope not in spec.SCOPES:
        raise ValueError(f"ámbito desconocido: {scope}")
    ficha = CURRENT_SCOPE.set(scope)
    try:
        return _route(registry, prompt, mode=mode, excluded=excluded, max_skills=max_skills, max_tokens=max_tokens)
    finally:
        CURRENT_SCOPE.reset(ficha)


def _route(registry, prompt: str, *, mode: str | None, excluded, max_skills: int, max_tokens: int) -> Decision:
    max_skills = max(1, min(int(max_skills), 3))
    d = Decision(mode=mode, budget={"max_skills": max_skills, "max_tokens": int(max_tokens), "used_tokens": 0})
    excluded = set(excluded or ())

    def _tok(sk) -> tuple[int, bool]:
        t = spec.est_tokens(sk.body)
        return min(t, d.budget["max_tokens"]), t > d.budget["max_tokens"]

    sk, _resto = registry.resolve(prompt)
    if sk is not None:                                                   # «/nombre»: decisión del usuario, no se discute
        t, cut = _tok(sk)
        d.selected.append(Selection(sk.id, sk.name, "explicit", 0, [], t, sk.plugin, cut))
        d.budget["used_tokens"] = t
        return d
    hits = registry.match(prompt, k=min(8, max_skills + len(excluded)), mode=mode)
    from app.skills.policy import execution
    loaded_bodies = set()
    for h in hits:
        fingerprint = " ".join(h.body.split()).casefold()
        if fingerprint and fingerprint in loaded_bodies:
            d.skipped.append({"id": h.id, "why": "duplicate"})
            continue
        if h.id in excluded:
            d.skipped.append({"id": h.id, "why": "excluded"})
            continue
        if execution(h) == "subagent":                                   # NEW-62: su cuerpo no entra en la conversación
            d.skipped.append({"id": h.id, "why": "subagent"})
            continue
        if len(d.selected) >= max_skills:
            d.skipped.append({"id": h.id, "why": "over_limit"})
            continue
        t, cut = _tok(h)
        if d.selected and d.budget["used_tokens"] + t > d.budget["max_tokens"]:
            d.skipped.append({"id": h.id, "why": "over_budget"})
            continue
        loaded_bodies.add(fingerprint)
        n, terms = explain(h, prompt)
        d.selected.append(Selection(h.id, h.name, "match", n, terms, t, h.plugin, cut))
        d.budget["used_tokens"] += t
    if not d.selected:
        _near_misses(d, registry, prompt, mode, excluded)
    return d


MAX_NEAR = 3


def _near_misses(d: Decision, registry, prompt: str, mode: str | None, excluded: set) -> None:
    """15-dic: sin activación, ¿qué skills ESTUVIERON CERCA y por qué no entraron? No se carga ningún cuerpo: el agente las ofrece
    al modelo como «posibles» (él decide con use_skill) y la interfaz explica el motivo. Solo las que el modelo puede lanzar."""
    diag = getattr(registry, "diagnose", None)
    if diag is None:
        return
    try:
        r = diag(prompt, mode=mode, k=6)
    except Exception:                                    # noqa: BLE001 — explicar nunca tumba el turno
        return
    from app.skills.policy import execution, model_may_invoke
    d.why_none = r.get("why_none") or ("excluded" if any(x.get("why") == "excluded" for x in d.skipped) else "")
    for c in r.get("candidates") or []:
        sk = registry.get(c["id"])
        if sk is None or c["id"] in excluded or not model_may_invoke(sk) or execution(sk) == "subagent":
            continue
        if c["status"] == "weak" and d.near:            # una coincidencia parcial: solo la mejor (con 100+ skills, el resto es ruido)
            break
        _n, terms = explain(sk, prompt)
        if not terms:
            continue
        d.near.append({"id": sk.id, "name": sk.name, "overlap": c["overlap"], "status": c["status"], "terms": terms[:4]})
        if len(d.near) >= MAX_NEAR:
            break


def near_hint(d: Decision, registry, *, max_desc: int = 160) -> str:
    """Capa de sistema (cola, solo este turno) con las casi-coincidencias: el modelo decide si cargar alguna con use_skill.
    Vacío si no hay ninguna. Las descripciones son las de la skill (texto del catálogo local, no del usuario)."""
    # Solo las AMBIGUAS (≥ 2 coincidencias reales empatadas): una coincidencia de una sola palabra es ruido con 100+ skills y
    # se queda en la explicación (`as_dict`) sin llegar al modelo.
    cand = [x for x in d.near if x.get("status") == "ambiguous"]
    if not cand:
        return ""
    lineas = []
    for x in cand:
        sk = registry.get(x["id"])
        if sk is None:
            continue
        desc = " ".join(str(sk.description or "").split())
        lineas.append(f"- {sk.id}: {desc[:max_desc - 1] + '…' if len(desc) > max_desc else desc}")
    if not lineas:
        return ""
    return ("Skills que podrían servir para esta petición (no se ha cargado ninguna porque varias encajan por igual):\n" + "\n".join(lineas)
            + "\nSi una encaja de verdad con lo que pide el usuario, llama a use_skill(name) ANTES de responder; si ninguna encaja, ignóralas.")


# ── exclusiones ──────────────────────────────────────────────────────────────
class SkillExclusions:
    """`skill_exclusions.json`: {"global": [...], "session:<conv>": [...], "project:<id>": [...]}."""

    def __init__(self, directory: str | Path):
        self.file = Path(directory) / "skill_exclusions.json"
        self._lock = threading.RLock()

    def _load(self) -> dict:
        try:
            d = json.loads(self.file.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    @staticmethod
    def _valid(scope: str) -> bool:
        base, _, ident = str(scope).partition(":")
        return (base == "global" and not ident) or (base in ("session", "project") and bool(re.fullmatch(r"[\w.-]{1,80}", ident)))

    def set(self, scope: str, skill: str, excluded: bool) -> None:
        if not self._valid(scope):
            raise ValueError("ámbito no válido (global, session:<id> o project:<id>)")
        if not re.fullmatch(r"[a-z0-9][a-z0-9:-]{0,80}", str(skill)):
            raise ValueError("identificador de skill no válido")
        with self._lock:
            d = self._load()
            cur = {str(x) for x in d.get(scope, [])}
            (cur.add if excluded else cur.discard)(skill)
            if cur:
                d[scope] = sorted(cur)
            else:
                d.pop(scope, None)
            self.file.parent.mkdir(parents=True, exist_ok=True)
            from app.platform_support.fsutil import atomic_write_text
            atomic_write_text(self.file, json.dumps(d, ensure_ascii=False, indent=1))

    def excluded_for(self, *, conv: str | None = None, project: str | None = None) -> set[str]:
        d = self._load()
        keys = ["global"] + ([f"session:{conv}"] if conv else []) + ([f"project:{project}"] if project else [])
        return {str(x) for k in keys for x in d.get(k, [])}


# ── auditoría ────────────────────────────────────────────────────────────────
class SkillAudit:
    """Una fila por skill activada: id, motivo, solapamiento y tokens. Jamás el texto del usuario. Sin ruta (incógnito): solo memoria."""

    def __init__(self, log: str | Path | None):
        self.log = Path(log) if log else None
        self._mem: list[dict] = []
        self._lock = threading.RLock()

    def record(self, conv: str, decision: Decision, *, mode: str | None = None) -> None:
        with self._lock:
            for s in decision.selected:
                row = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "conv": str(conv or "agent"), "skill": s.id, "reason": s.reason,
                       "overlap": s.overlap, "tokens": s.tokens, "mode": mode or decision.mode, "plugin": s.plugin}
                self._mem.append(row)
                self._mem = self._mem[-200:]
                if self.log is not None:
                    self.log.parent.mkdir(parents=True, exist_ok=True)
                    with self.log.open("a", encoding="utf-8") as fh:
                        fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    def rows(self) -> list[dict]:
        return list(self._mem)


def prefer_web_search(decision: Decision) -> None:
    """No seleccionar diseño sin red por coincidencia temática en una búsqueda."""
    for selection in list(decision.selected):
        if selection.id == "diseno-web" and selection.reason in {"match", "capability"}:
            decision.selected.remove(selection)
            decision.skipped.append({"id": selection.id, "why": "web_search_requested"})
