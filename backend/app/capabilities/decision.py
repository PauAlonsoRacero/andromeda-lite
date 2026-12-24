"""decision.py — AND-314/316/317/318/320: Decisión de capacidades (misma forma que la de modelos: reproducible y con razón).

Fases (cada una SOLO estrecha): observar → filtros duros → exclusiones/efectos → recuperación → verificación (solo con efectos) →
tres estados (ROUTE | CLARIFY | NINGUNA) → requisitos del modelo → entrega (auto | bajo demanda | lista completa) → divulgación.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Callable

from app.core.bm25 import fold

from . import filters
from .registry import Capability, CapabilityRegistry
from .retrieval import HybridRetriever

VERSION = "caps-1"
LEVELS = ["low", "mid", "high", "ultra"]
# Umbrales por NIVEL DE RIESGO (no uno único): punto de partida, se recalibran con el banco (evalbench.calibrate_thresholds).
RISK_THRESHOLDS = {"low": 0.30, "medium": 0.40, "high": 0.55, "destructive": 0.70}
RISK_FLOOR = {"low": "", "medium": "", "high": "high", "destructive": "high"}
MARGIN_SURE = 0.20       # con confianza ≥ umbral + esto, un margen pequeño NO frena la ruta (hay evidencia fuerte aunque haya rival cercano)
ESCAPE = re.compile(r"\[sin-router\]", re.I)
DISCLOSURE = ("name", "description", "body", "resources")


@dataclass
class ModelRequirements:
    tools: bool = False
    vision: bool = False
    min_ctx: int = 0
    structured: bool = False
    risk: str = "low"
    min_level: str = ""


def requirements_for(cap: Capability) -> ModelRequirements:
    floor = max([x for x in (RISK_FLOOR.get(cap.risk, ""), cap.min_model_level) if x], key=lambda x: LEVELS.index(x), default="")
    return ModelRequirements(cap.requires_tools or bool(cap.tools), cap.requires_vision, cap.min_ctx, cap.structured_output, cap.risk, floor)


def eligible_models(req: ModelRequirements, model_by_level: dict[str, str], caps: Callable[[str], dict]) -> tuple[dict[str, str], list[str]]:
    """Filtros DUROS sobre el enrutador de modelos: desconocido (None) no cumple un requisito duro."""
    ok, why = {}, []
    for lvl, m in model_by_level.items():
        c = caps(m) or {}
        if req.min_level and LEVELS.index(lvl) < LEVELS.index(req.min_level):
            why.append(f"{lvl}: {m} bajo el suelo {req.min_level}")
        elif req.tools and c.get("tools") is not True:
            why.append(f"{lvl}: {m} sin herramientas verificadas")
        elif req.vision and c.get("vision") is not True:
            why.append(f"{lvl}: {m} sin visión verificada")
        elif req.min_ctx and (c.get("ctx_max") or 0) < req.min_ctx:
            why.append(f"{lvl}: {m} contexto insuficiente")
        else:
            ok[lvl] = m
    return ok, why


@dataclass
class CapabilityDecision:
    request_id: str
    outcome: str = "NINGUNA"                         # ROUTE | CLARIFY | NINGUNA
    capability_id: str | None = None
    alternatives: list[str] = field(default_factory=list)
    missing_inputs: list[str] = field(default_factory=list)
    pause: bool = False                              # CLARIFY: pausa durable para preguntar
    discarded: list[dict] = field(default_factory=list)
    k: int = 0
    retrieval_reason: str = ""
    delivery_mode: str = "none"                      # auto | on_demand | full_list | none
    disclosure: dict = field(default_factory=dict)   # id → nivel
    tokens: int = 0
    requirements: dict | None = None
    eligible_levels: list[str] = field(default_factory=list)
    reason: str = ""
    pool: list[str] = field(default_factory=list)
    adjusted: bool = False
    confidence: float = 0.0                          # puntuación del mejor candidato (para calibrar umbrales por embedder)
    margin: float = 1.0                              # ventaja del mejor sobre la mejor rival (1.0 = sin rival); el umbral `margin` abstiene si es corta
    version: str = VERSION

    def as_dict(self) -> dict:
        return asdict(self)


def _missing(cap: Capability, query: str, provided: dict) -> list[str]:
    out = []
    for name in cap.required_inputs:
        pat = cap.input_patterns.get(name)
        if provided.get(name) or (pat and re.search(pat, query, re.I)):
            continue
        out.append(name)
    return out


def choose_delivery(model_reliability: str | None) -> str:
    """Bajo demanda solo con modelos de llamadas FIABLES a herramientas; el resto, inyección automática."""
    return "on_demand" if model_reliability == "fiable" else "auto"


def finalize_delivery(d: CapabilityDecision, model_reliability: str | None) -> CapabilityDecision:
    """Una sola vuelta de ajuste: si el modelo final cambia el modo, se recalcula UNA vez (nunca bucles)."""
    if d.delivery_mode in ("auto", "on_demand") and not d.adjusted:
        nuevo = choose_delivery(model_reliability)
        if nuevo != d.delivery_mode:
            d.delivery_mode, d.adjusted = nuevo, True
            d.reason += f" · entrega ajustada a {nuevo} por el modelo final"
    return d


def plan_disclosure(chosen: Capability | None, others: list[Capability], budget: int, *, max_names: int = 12) -> tuple[dict, int]:
    """Nombre → descripción → cuerpo → recursos según presupuesto. La lista completa NUNCA se inyecta."""
    plan, used = {}, 0
    if chosen:
        for lvl, key in ((2, "body"), (1, "description")):
            c = chosen.token_cost.get(key, 0) + chosen.token_cost.get("name", 0)
            if used + c <= budget:
                plan[chosen.id], used = lvl, used + c
                break
        else:
            plan[chosen.id], used = 0, chosen.token_cost.get("name", 8)
    for o in others[:max_names]:
        c = o.token_cost.get("name", 8)
        if used + c > budget:
            break
        plan[o.id], used = 0, used + c
    return plan, used


@dataclass
class RouterContext:
    registry: CapabilityRegistry
    retriever: HybridRetriever
    policy: filters.FilterPolicy = field(default_factory=filters.FilterPolicy)
    thresholds: dict = field(default_factory=lambda: dict(RISK_THRESHOLDS))
    budget_tokens: int = 800
    no_retrieve_below: int | None = None                # AND-330: bajo este tamaño de catálogo, lista completa
    verifier: Callable | None = None                    # AND-329: (query, cap) → (etiqueta, puntuación)
    model_by_level: dict | None = None
    model_caps: Callable[[str], dict] | None = None
    model_reliability: Callable[[str], str | None] | None = None


def route_capabilities(query: str, ctx: RouterContext, *, request_id: str = "", provided_inputs: dict | None = None, max_k: int = 5) -> CapabilityDecision:
    d = CapabilityDecision(request_id=request_id)
    razones = []
    if ESCAPE.search(query or ""):
        d.reason = "escapatoria [sin-router]: enrutado desactivado en este mensaje"
        return d
    q = ESCAPE.sub("", query or "").strip()
    permitidas, descartadas = filters.apply(ctx.registry.all(), ctx.policy)
    d.discarded.extend(descartadas)
    # exclusiones declaradas y efectos sin política (se descartan, nunca se enrutan solos)
    fq, cands = fold(q), []
    for c in permitidas:
        hit = next((e for e in c.exclusions if fold(e) and fold(e) in fq), None)
        if hit:
            d.discarded.append({"id": c.id, "reason": f"exclusión «{hit}»"})
        elif (c.effects or c.risk in ("high", "destructive")) and not (c.exclusions and c.confirm_policy):
            d.discarded.append({"id": c.id, "reason": "efectos sin exclusiones/confirmación declaradas"})
        else:
            cands.append(c)
    if ctx.no_retrieve_below is not None and len(cands) < ctx.no_retrieve_below:
        d.delivery_mode = "full_list"
        d.disclosure = {c.id: 0 for c in cands}
        d.tokens = sum(c.token_cost.get("name", 8) for c in cands)
        d.reason = f"catálogo pequeño ({len(cands)} < {ctx.no_retrieve_below}): lista completa estable, sin búsqueda"
        return d
    r = ctx.retriever.search(q, cands, max_k=max_k)
    d.k, d.retrieval_reason, d.pool = r.k, r.reason, r.pool
    razones.append(f"recuperación: K={r.k} ({r.reason})")
    ids = [h.id for h in r.hits]
    ids = filters.intersect(ids, cands)                 # nunca reintroduce lo descartado
    hits = [h for h in r.hits if h.id in ids]
    for h in list(hits):                                # verificación del par (solo con efectos)
        cap = ctx.registry.get(h.id)
        if ctx.verifier and cap and cap.effects:
            etiqueta, _ = ctx.verifier(q, cap)
            if etiqueta == "mismatch":
                d.discarded.append({"id": h.id, "reason": "verificador: desajuste consulta-capacidad"})
                hits.remove(h)
            elif etiqueta == "missing_input":
                h.confidence = max(h.confidence, ctx.thresholds.get(cap.risk, 0.4))
    if not hits:
        d.reason = " · ".join(razones + ["ninguna capacidad aplicable: el modelo resuelve libremente"])
        return d
    top = hits[0]
    d.confidence = round(float(top.confidence), 4)
    d.margin = float(getattr(r, "margin", 1.0))
    cap = ctx.registry.get(top.id)
    umbral = ctx.thresholds.get(cap.risk, 0.4) + (0.0 if ctx.retriever.embedder is not None else 0.15)   # solo BM25: más exigente
    faltan = _missing(cap, q, provided_inputs or {})
    ver_missing = bool(ctx.verifier and cap.effects and ctx.verifier(q, cap)[0] == "missing_input")
    if (faltan or ver_missing) and top.confidence >= min(umbral, ctx.thresholds.get("medium", 0.4)):
        # preguntar es seguro aunque la confianza no llegue al umbral de ejecución: nada se ejecuta hasta tener las entradas
        d.outcome, d.capability_id, d.missing_inputs, d.pause = "CLARIFY", cap.id, faltan or ["(según verificador)"], True
        d.reason = " · ".join(razones + [f"encaja «{cap.id}» pero faltan entradas obligatorias: {', '.join(d.missing_inputs)}"])
        return d
    if top.confidence < umbral:
        d.discarded.append({"id": top.id, "reason": f"confianza {top.confidence:.2f} < umbral {cap.risk} {umbral:.2f}"})
        d.reason = " · ".join(razones + [f"bajo el umbral de riesgo «{cap.risk}»: no se ofrece"])
        return d
    margen_min = float(ctx.thresholds.get("margin", 0.0) or 0.0)
    if margen_min > 0 and len(hits) >= 2 and d.margin < margen_min and top.confidence < umbral + MARGIN_SURE:
        # 5-dic (auditoría): casi todas las rutas equivocadas eran un «cúmulo ambiguo» con la mejor apenas por delante de otra
        d.discarded.append({"id": top.id, "reason": f"candidatas casi empatadas: margen {d.margin:.2f} < {margen_min:.2f}"})
        d.reason = " · ".join(razones + [f"elección ambigua (margen {d.margin:.2f} < {margen_min:.2f} con confianza {top.confidence:.2f}): no se ofrece"])
        return d
    req = requirements_for(cap)
    d.requirements = asdict(req)
    if ctx.model_by_level is not None and ctx.model_caps is not None:
        ok, why = eligible_models(req, ctx.model_by_level, ctx.model_caps)
        d.eligible_levels = list(ok)
        if not ok:
            d.discarded.append({"id": cap.id, "reason": "ningún modelo disponible puede ejecutarla: " + "; ".join(why)})
            d.reason = " · ".join(razones + ["capacidad inejecutable con los modelos disponibles: no se ofrece"])
            return d
        lvl = min(ok, key=LEVELS.index)
        rel = ctx.model_reliability(ok[lvl]) if ctx.model_reliability else None
    else:
        rel = None
    d.outcome, d.capability_id = "ROUTE", cap.id
    d.alternatives = [h.id for h in hits[1:]]
    d.delivery_mode = choose_delivery(rel)
    others = [ctx.registry.get(i) for i in d.alternatives]
    d.disclosure, d.tokens = plan_disclosure(cap, [o for o in others if o], ctx.budget_tokens)
    d.reason = " · ".join(razones + [f"ROUTE «{cap.id}» (confianza {top.confidence:.2f} ≥ {umbral:.2f}); entrega {d.delivery_mode}"])
    return d


class DeliveryState:
    """AND-317: nunca se busca dos veces en un turno."""

    def __init__(self):
        self.searched = False

    def allow_search(self) -> bool:
        if self.searched:
            return False
        self.searched = True
        return True
