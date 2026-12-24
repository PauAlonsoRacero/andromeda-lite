"""router_v2.py — Router v2 (P23): requisitos duros → dificultad → política (umbrales, swap, rutas) → nivel."""
from __future__ import annotations

from typing import Callable

from . import difficulty, policy
from .features import Features, extract
from .requirements import NoViable, eligible

LEVELS = ["low", "mid", "high", "ultra"]


def route(prompt: str, *, model_by_level: dict[str, str] | None = None, caps: Callable[[str], dict] | None = None,
          loaded_model: str | None = None, hardware_max_level: str | None = None, images: int = 0, needs_tools: bool = False,
          history: list | None = None, cfg: dict | None = None, judge=None, min_level: str | None = None,
          tool_schema_tokens: int = 0, reserved_output: int = 0, strict: bool = False):
    """Devuelve (PowerDecision, features, trazas). Cada etapa añade una línea a `reason`.

    AME-011: requisitos DUROS (capacidad del modelo, contexto prompt+historial+esquemas+salida reservada, tope de hardware,
    suelo `min_level`) separados de PREFERENCIAS (dificultad, rutas, intención, modelo cargado). Con `strict=True` y
    `model_by_level`, si la intersección dura es vacía → `decision.no_viable` (NoViable con motivos) y `level == ""`; nunca
    un nivel que no cumpla. Sin `strict` se conserva el comportamiento anterior (nivel + aviso)."""
    from app.core.linear_orchestrator import PowerDecision, _cap_by_hardware, _nearest_available
    cfg = cfg or policy.load()
    f: Features = extract(prompt, images=images, needs_tools=needs_tools, history=history)
    razones, trazas = [], {"features": f.__dict__}
    disponibles = dict(model_by_level or {})
    from .features import _calib
    hist_tok = sum(int(len(str(h)) / _calib["factor"]) + 1 for h in (history or []))
    needed = f.tokens + hist_tok + int(tool_schema_tokens or 0)
    trazas["contexto_necesario"] = needed + int(reserved_output or 0)
    motivos: list[str] = []
    if caps and disponibles:                              # AME-011: siempre (antes solo con imagen/herramientas): el contexto es un requisito duro
        disponibles, motivos = eligible(disponibles, f, caps, needed_tokens=needed, reserved_output=reserved_output)
        if motivos or f.has_image or f.needs_tools:
            razones.append("requisitos: " + (", ".join(motivos) if motivos else "todos los niveles cumplen"))
        trazas["descartados"] = motivos
    sc, why = difficulty.score(prompt)
    razones.append(f"dificultad {sc:.2f} ({why})")
    lvl = policy.level_for(sc, cfg)
    if (f.code or f.math) and LEVELS.index(lvl) < LEVELS.index("high"):
        lvl = "high"                                     # código o matemáticas: mínimo «high» (las reglas léxicas lo infravaloran)
        razones.append("código/matemáticas → mínimo high")
    ruta = policy.match_route(prompt, f, cfg)
    if ruta and ruta.get("prefer") in LEVELS:
        lvl = ruta["prefer"]
        razones.append(f"ruta «{ruta.get('name', ruta.get('match', '?'))}» → {lvl}")
    if ruta:
        pref = ruta.get("_prefer") or {}
        if pref.get("min_level") and LEVELS.index(lvl) < LEVELS.index(pref["min_level"]):
            lvl = pref["min_level"]
            razones.append(f"ruta «{ruta.get('name')}»: mínimo {lvl}")
        if pref.get("max_level") and LEVELS.index(lvl) > LEVELS.index(pref["max_level"]):
            lvl = pref["max_level"]
            razones.append(f"ruta «{ruta.get('name')}»: máximo {lvl}")
    from .signals import parse_intent
    intent = parse_intent(prompt)                        # P35: intención explícita multilingüe
    if intent.get("min_level") and LEVELS.index(lvl) < LEVELS.index(intent["min_level"]):
        lvl = intent["min_level"]
        razones.append(f"intención explícita: mínimo {lvl}")
    if intent.get("max_level") and LEVELS.index(lvl) > LEVELS.index(intent["max_level"]):
        lvl = intent["max_level"]
        razones.append(f"intención explícita: máximo {lvl}")
    trazas["intent"] = intent
    from . import complexity                             # NEW-31: confianza del estimador y juez local acotado (apagado por defecto)
    if complexity.settings(cfg)["enabled"]:
        est = complexity.estimate(prompt, cfg, judge=judge)
        delta = LEVELS.index(est.level) - LEVELS.index(policy.level_for(sc, cfg))
        techo = min((LEVELS.index(x) for x in (intent.get("max_level"), (ruta or {}).get("_prefer", {}).get("max_level"))
                     if x in LEVELS), default=len(LEVELS) - 1)
        nuevo = LEVELS[max(0, min(techo, LEVELS.index(lvl) + delta))]
        trazas["complexity"] = {"confidence": est.confidence, "judged": est.judged, "escalated": est.escalated}
        if nuevo != lvl:
            razones.append(f"complejidad: confianza {est.confidence:.2f}{' · juez local' if est.judged else ''} → {nuevo}")
            lvl = nuevo
    if min_level in LEVELS and LEVELS.index(lvl) < LEVELS.index(min_level):   # r2 AND-320: suelo de riesgo de la capacidad elegida
        lvl = min_level
        razones.append(f"capacidad elegida exige mínimo {min_level}")
    # --- Requisitos duros (AME-011): capacidad ∩ hardware ∩ suelo ---
    cap_i = LEVELS.index(hardware_max_level) if hardware_max_level in LEVELS else len(LEVELS) - 1
    suelo_i = LEVELS.index(min_level) if min_level in LEVELS else 0
    if strict and model_by_level:
        pool = {lv: m for lv, m in disponibles.items() if lv in LEVELS}
        motivos_nv = list(motivos)
        for lv in list(pool):
            if LEVELS.index(lv) > cap_i:
                motivos_nv.append(f"{lv}: supera el tope de hardware ({hardware_max_level})")
                del pool[lv]
            elif LEVELS.index(lv) < suelo_i:
                motivos_nv.append(f"{lv}: por debajo del suelo exigido ({min_level})")
                del pool[lv]
        if not pool:
            nv = NoViable(reasons=motivos_nv or ["sin modelos asignados a ningún nivel"], hardware_max_level=hardware_max_level,
                          min_level=min_level, needed_tokens=needed + int(reserved_output or 0))
            razones.append("no viable: " + "; ".join(nv.reasons))
            trazas["no_viable"] = nv.to_dict()
            dec = PowerDecision(level="", score=round(sc, 2), forced=False, reason=" · ".join(razones))
            dec.no_viable = nv
            return dec, f, trazas
        idx = sorted(LEVELS.index(lv) for lv in pool)
        li = LEVELS.index(lvl)
        # Preferencias: el nivel deseado; si no es viable, el viable más alto por debajo; si no hay, el más bajo por encima.
        if loaded_model:
            cargado = next((lv for lv, m in pool.items() if m == loaded_model), None)
            if cargado and LEVELS.index(cargado) >= li:
                razones.append(f"se mantiene {loaded_model} (ya cargado y basta)")
                li = LEVELS.index(cargado)
        elegido = max((i for i in idx if i <= li), default=min(idx))
        if elegido != LEVELS.index(lvl) and not (loaded_model and LEVELS[elegido] == next((lv for lv, m in pool.items() if m == loaded_model), None)):
            razones.append(f"ajustado a {LEVELS[elegido]} por hardware o modelos disponibles")
        return PowerDecision(level=LEVELS[elegido], score=round(sc, 2), forced=False, reason=" · ".join(razones)), f, trazas
    # Penalización por cambio de modelo: si el modelo YA cargado es de un nivel suficiente, se mantiene (Lite: uno a la vez)
    if loaded_model and disponibles:
        cargado = next((lv for lv, m in disponibles.items() if m == loaded_model), None)
        if cargado and LEVELS.index(cargado) >= LEVELS.index(lvl):
            razones.append(f"se mantiene {loaded_model} (ya cargado y basta)")
            lvl = cargado
    capped = _cap_by_hardware(lvl, hardware_max_level)
    if disponibles and capped not in disponibles:
        capped = _nearest_available(capped, set(disponibles))
    if capped != lvl:
        razones.append(f"ajustado a {capped} por hardware o modelos disponibles")
    if not disponibles and model_by_level:
        razones.append("ningún modelo cumple los requisitos: se avisará al usuario")
    return PowerDecision(level=capped, score=round(sc, 2), forced=False, reason=" · ".join(razones)), f, trazas
