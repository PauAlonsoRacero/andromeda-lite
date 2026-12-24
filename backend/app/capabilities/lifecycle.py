"""lifecycle.py — AND-319, 322, 323, 324, 326, 327, 329: grafo de prerrequisitos, imposición por coste del error, retroalimentación,
retirada por modelo, descubrimiento (solo sugerir), pasarela de herramientas MCP y verificador par consulta-capacidad."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

from . import filters
from .embedder import cosine
from .registry import Capability, CapabilityRegistry
from .retrieval import bm25


# ── AND-319: prerrequisitos y cadenas ──────────────────────────────────────────
def expand_with_producers(target_id: str, reg: CapabilityRegistry, *, have: set[str] | None = None, max_tokens: int = 400, depth: int = 3) -> tuple[list[str], list[str]]:
    """→ (orden de ejecución, tipos sin productor). Añade los productores de lo que el objetivo consume dentro del presupuesto."""
    have = set(have or ())
    orden: list[str] = []
    sin: list[str] = []
    usados = {"t": 0}

    def visita(cid: str, nivel: int) -> None:
        cap = reg.get(cid)
        if cap is None or cid in orden:
            return
        for tipo in cap.consumes:
            if tipo in have:
                continue
            prod = next((c for c in reg.searchable() if tipo in c.produces and c.id != cid), None)
            if prod is None or nivel >= depth:
                if tipo not in sin:
                    sin.append(tipo)
                continue
            coste = prod.token_cost.get("description", 40)
            if usados["t"] + coste > max_tokens:
                if tipo not in sin:
                    sin.append(tipo)
                continue
            usados["t"] += coste
            visita(prod.id, nivel + 1)
            have.update(prod.produces)
        if cid not in orden:
            orden.append(cid)

    visita(target_id, 0)
    return orden, sin


class ChainStats:
    """Cadenas habituales entre skills aprendidas del uso real: se SUGIEREN, nunca se imponen."""

    def __init__(self):
        self.pairs: dict[tuple[str, str], int] = {}

    def observe(self, a: str, b: str) -> None:
        self.pairs[(a, b)] = self.pairs.get((a, b), 0) + 1

    def suggest_next(self, a: str, min_count: int = 3) -> list[str]:
        return [b for (x, b), n in sorted(self.pairs.items(), key=lambda t: -t[1]) if x == a and n >= min_count]


def inherit_route(parent_decision: dict | None) -> dict:
    """El subagente recibe la ruta elegida por su padre (hook de subagentes)."""
    if not parent_decision or parent_decision.get("outcome") != "ROUTE":
        return {}
    return {"parent_route": {"capability_id": parent_decision["capability_id"], "request_id": parent_decision.get("request_id", "")}}


# ── AND-322: niveles de imposición ─────────────────────────────────────────────
def enforcement_level(cap: Capability, *, breaks_if_skipped: bool = False, project_gate: bool = False) -> str:
    return "hard" if (cap.risk in ("high", "destructive") or breaks_if_skipped or project_gate) else "soft"


@dataclass
class Enforcer:
    asked: set = field(default_factory=set)
    log: list = field(default_factory=list)

    def check_write(self, cap: Capability, *, loaded: bool, level: str, escape: bool = False) -> tuple[str, str]:
        """«hard»: bloquea las escrituras hasta cargar la capacidad (y explica). «soft»: nunca bloquea; una línea y una pregunta, una vez."""
        if escape:
            self.log.append(("escape", cap.id))
            return "allow", "escapatoria [sin-router] del usuario (registrada)"
        if loaded:
            return "allow", ""
        if level == "hard":
            return "block", f"Carga primero «{cap.name}»: es de riesgo {cap.risk} y las escrituras quedan bloqueadas hasta entonces."
        if cap.id in self.asked:
            return "allow", ""
        self.asked.add(cap.id)
        return "advise", f"Ruta sugerida: «{cap.name}». ¿La uso?"


# ── AND-323: retroalimentación ─────────────────────────────────────────────────
@dataclass
class _Rec:
    verdicts: list = field(default_factory=list)       # "useful" | "harmful" | "neutral"
    ctx_useful: list = field(default_factory=list)
    ctx_harmful: list = field(default_factory=list)
    announced: int = 0
    loaded: int = 0
    followed: int = 0
    state: str = "active"


STATE_MULT = {"active": 1.0, "suspicious": 0.6, "archived": 0.0}


class CapabilityFeedback:
    def __init__(self):
        self.recs: dict[str, _Rec] = {}

    def _r(self, cid: str) -> _Rec:
        return self.recs.setdefault(cid, _Rec())

    def seen(self, cid: str, *, loaded: bool = False, followed: bool = False) -> None:
        r = self._r(cid)
        r.announced += 1
        r.loaded += int(loaded)
        r.followed += int(followed)

    def record(self, cid: str, verdict: str, *, vec=None, reason: str = "") -> None:
        r = self._r(cid)
        r.verdicts.append(verdict)
        if vec is not None:
            (r.ctx_useful if verdict == "useful" else r.ctx_harmful if verdict == "harmful" else []).append(list(vec))
        self._update(r)

    def relabel(self, cid: str, index: int, verdict: str) -> None:
        r = self._r(cid)
        r.verdicts[index] = verdict
        self._update(r)

    @staticmethod
    def _update(r: _Rec) -> None:
        v = r.verdicts
        if len(v) >= 3 and all(x == "harmful" for x in v[-3:]):
            r.state = "archived"
            return
        recientes = v[-10:]
        tasa = recientes.count("harmful") / len(recientes) if recientes else 0.0
        if r.state == "archived":
            return
        if len(recientes) >= 4 and tasa >= 0.5:
            r.state = "suspicious"
        elif r.state == "suspicious" and v[-5:].count("harmful") / max(1, len(v[-5:])) < 0.3:
            r.state = "active"                           # se restaura sola al mejorar

    def score(self, cid: str, similarity: float, qvec=None) -> float:
        r = self.recs.get(cid)
        if r is None or not r.verdicts:
            return similarity                            # sin evidencia: solo similitud, sin penalización
        n = len(r.verdicts)
        tasa = (r.verdicts.count("useful") + 1) / (n + 2)
        bono = 0.1 * (tasa - 0.5)
        ctx = 0.0
        if qvec is not None:
            u = max((cosine(qvec, x) for x in r.ctx_useful), default=0.0)
            h = max((cosine(qvec, x) for x in r.ctx_harmful), default=0.0)
            ctx = 0.1 * u - 0.15 * h                     # el contexto dañino pesa más
        return (similarity + bono + ctx) * STATE_MULT[r.state]

    def state(self, cid: str) -> str:
        return self.recs[cid].state if cid in self.recs else "active"


# ── AND-324: retirada por modelo ───────────────────────────────────────────────
def should_retire(unaided: float, other_with: float, other_without: float, *, high: float = 0.8, min_gain: float = 0.1) -> tuple[bool, dict]:
    """Retira para ESTE modelo solo si sin ayuda ya rinde alto Y otro modelo sí gana con la skill (no retira skills que nunca funcionaron)."""
    gana_otro = (other_with - other_without) >= min_gain
    nunca = other_with <= 0.0 and other_without <= 0.0
    retira = unaided >= high and gana_otro and not nunca
    return retira, {"unaided": unaided, "other_gain": round(other_with - other_without, 3), "never_worked": nunca}


# ── AND-326: descubrimiento (solo sugerir) ─────────────────────────────────────
def suggest_uninstalled(query: str, installed_best_conf: float, external: list[Capability], seen: set[str], *, min_conf: float = 0.5, margin: float = 0.15) -> list[str]:
    """Máximo dos líneas con origen y comando; nunca instala; no repite nombre en la sesión; candidatos de riesgo no se muestran."""
    from .retrieval import lexical_overlap
    cand = [c for c in external if c.risk in ("low", "medium") and c.scan_findings == 0 and c.name not in seen]
    punt = sorted(((lexical_overlap(query, " ".join(c.texts())), c) for c in cand), key=lambda t: -t[0])
    out = []
    for conf, c in punt:
        if conf >= min_conf and conf >= installed_best_conf + margin and len(out) < 2:
            out.append(f"Existe «{c.name}» ({c.origin}); instalar: andromeda skills install {c.origin}/{c.name}")
            seen.add(c.name)
    return out


# ── AND-327: pasarela MCP con tres meta-herramientas ───────────────────────────
@dataclass
class McpTool:
    id: str
    server: str
    name: str
    description: str
    schema: dict = field(default_factory=dict)


class McpGateway:
    META = [{"name": "buscar_herramientas", "description": "Busca herramientas por palabras clave."},
            {"name": "obtener_esquema", "description": "Devuelve el esquema completo de una herramienta."},
            {"name": "llamar_herramienta", "description": "Ejecuta una herramienta del servidor (requiere haber pedido su esquema)."}]

    def __init__(self, tools: list[McpTool], policy: filters.FilterPolicy, call_fn: Callable[[McpTool, dict], str],
                 sanitize: Callable[[str], str] = lambda s: s):
        self.tools = {t.id: t for t in tools}
        self.policy, self.call_fn, self.sanitize = policy, call_fn, sanitize
        self.loaded: set[str] = set()

    def definitions(self) -> list[dict]:
        return list(self.META)                           # siempre tres, con 3 o con 300 herramientas conectadas

    def _allowed(self, tid: str) -> bool:
        t = self.tools.get(tid)
        return bool(t) and tid not in self.policy.blocked_ids and (self.policy.allowed_ids is None or tid in self.policy.allowed_ids)

    def buscar(self, query: str, k: int = 5) -> list[dict]:
        docs = {i: f"{t.name} {t.description}" for i, t in self.tools.items() if self._allowed(i)}
        sc = bm25(query, docs)
        return [{"id": i, "description": self.tools[i].description[:200]} for i, s in sorted(sc.items(), key=lambda t: -t[1])[:k] if s > 0]

    def esquema(self, tid: str) -> dict:
        if not self._allowed(tid):
            return {"error": "herramienta no disponible"}
        self.loaded.add(tid)
        return {"id": tid, "schema": self.tools[tid].schema}

    def llamar(self, tid: str, args: dict) -> dict:
        if not self._allowed(tid):
            return {"error": "herramienta bloqueada o inexistente"}      # nunca reintroduce lo filtrado
        if tid not in self.loaded:
            return {"error": "pide primero el esquema con obtener_esquema"}
        req = self.tools[tid].schema.get("required", [])
        falta = [r for r in req if r not in (args or {})]
        if falta:
            return {"error": f"faltan argumentos obligatorios: {falta}"}
        return {"result": self.sanitize(self.call_fn(self.tools[tid], args))}


# ── AND-329: verificador par consulta-capacidad ────────────────────────────────
class PairVerifier:
    """`predict(query, ficha) → {"ok": p, "mismatch": p, "missing_input": p}` (un cross-encoder o modelo de decisión local pequeño).
    Se aplica solo a capacidades con efectos; el umbral por riesgo se calibra en una partición distinta de la de prueba."""

    def __init__(self, predict: Callable[[str, str], dict], thresholds: dict | None = None):
        self.predict = predict
        self.thresholds = thresholds or {"low": 0.5, "medium": 0.6, "high": 0.75, "destructive": 0.9}

    def __call__(self, query: str, cap: Capability) -> tuple[str, float]:
        p = self.predict(query, " ".join(cap.texts()))
        etiqueta = max(p, key=p.get)
        if etiqueta == "ok" and p["ok"] < self.thresholds.get(cap.risk, 0.75):
            return "mismatch", p["ok"]
        return etiqueta, p[etiqueta]

    def calibrate(self, calib: list[tuple[str, Capability, bool]], *, target_false: float = 0.02) -> dict:
        """calib: (consulta, capacidad, ¿era correcta?) de la partición de calibración. Sube el umbral hasta cumplir la falsa ruta objetivo."""
        for risk in self.thresholds:
            filas = [(self.predict(q, " ".join(c.texts())).get("ok", 0.0), ok) for q, c, ok in calib if c.risk == risk]
            if not filas:
                continue
            for th in [x / 100 for x in range(50, 100, 5)]:
                ruteadas = [ok for p, ok in filas if p >= th]
                if not ruteadas or ruteadas.count(False) / len(ruteadas) <= target_false:
                    self.thresholds[risk] = max(self.thresholds[risk], th) if risk in ("high", "destructive") else th
                    break
        return dict(self.thresholds)
