"""complexity.py — estimador de complejidad con confianza, escalado acotado y regla de privacidad (NEW-31).

Amplía el router v2 (no lo sustituye):
  · `estimate`: la dificultad de siempre (`difficulty.score`: reglas léxicas + vecinos) más una CONFIANZA = distancia al
    umbral más cercano. Solo cuando la puntuación cae en la franja dudosa (`judge_band`) se consulta un juez LOCAL acotado
    (una llamada, su veredicto se limita a ±1 nivel de lo que dicen las reglas; si falla, se ignora).
  · Baja confianza → se sube UN nivel antes de responder (más vale pasarse que quedarse corto).
  · `escalate`: tras responder, si la confianza de la respuesta (`core/confidence.py`) es baja, sube un nivel con un tope
    duro de escaladas y niveles estrictamente crecientes: nunca hay bucles.
  · `plan_target`: si el usuario lo autorizó (`long_context.enabled` + un proveedor remoto confirmado), un documento muy
    largo puede ir a un modelo de contexto largo. La privacidad manda sobre el coste: un contenido S3 (NEW-29) nunca va a la
    nube, y un modelo remoto declarado como «barato» en un nivel se descarta si el contenido es privado.
Todo está APAGADO por defecto (`config/routing.yaml` → `complexity.enabled: false`) hasta medirlo con `eval/routing_eval.py`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

LEVELS = ["low", "mid", "high", "ultra"]
DEFAULTS = {"enabled": False, "judge_band": 0.05, "low_confidence": 0.5, "response_low_confidence": 0.5,
            "max_escalations": 1,
            "long_context": {"enabled": False, "min_tokens": 24000, "model": ""}}
_HARD_MAX_ESCALATIONS = 2                 # aunque la configuración pida más


def settings(cfg: dict | None) -> dict:
    c = {**DEFAULTS, **((cfg or {}).get("complexity") or {})}
    c["long_context"] = {**DEFAULTS["long_context"], **(c.get("long_context") or {})}
    return c


@dataclass
class Estimate:
    score: float
    level: str
    confidence: float
    why: str
    judged: bool = False
    escalated: bool = False
    trace: list = field(default_factory=list)


def _thresholds(cfg: dict | None) -> dict:
    from . import policy
    return (cfg or {}).get("thresholds") or policy.DEFAULTS["thresholds"]


def confidence_of(score: float, cfg: dict | None = None) -> float:
    """1 = lejos de cualquier umbral; 0 = justo en un umbral."""
    t = _thresholds(cfg)
    margen = min(abs(score - v) for v in t.values())
    band = max(settings(cfg)["judge_band"], 1e-6)
    return round(min(1.0, margen / (2 * band)), 3)


def estimate(prompt: str, cfg: dict | None = None, *, judge: Callable[[str], str | None] | None = None) -> Estimate:
    from . import difficulty, policy
    c = settings(cfg)
    sc, why = difficulty.score(prompt)
    lvl = policy.level_for(sc, {"thresholds": _thresholds(cfg)})
    conf = confidence_of(sc, cfg)
    e = Estimate(score=round(sc, 3), level=lvl, confidence=conf, why=why)
    if judge and conf < 0.5:                                          # franja dudosa: juez local acotado (una sola llamada)
        try:
            j = judge(prompt)
        except Exception:                                             # noqa: BLE001 — juez caído: mandan las reglas
            j = None
        if j in LEVELS:
            i = LEVELS.index(lvl)
            j = LEVELS[max(i - 1, min(i + 1, LEVELS.index(j)))]       # acotado a ±1 nivel
            e.trace.append(f"juez local: {j}")
            e.level, e.judged, e.confidence = j, True, max(conf, 0.6)
    if e.confidence < c["low_confidence"] and not e.judged and LEVELS.index(e.level) + 1 < len(LEVELS):
        e.level = LEVELS[LEVELS.index(e.level) + 1]
        e.escalated = True
        e.trace.append(f"confianza {e.confidence:.2f} < {c['low_confidence']} → sube a {e.level}")
    return e


def escalate(level: str, response_confidence: float, *, history: list[str] | None = None, cfg: dict | None = None,
             available: set[str] | None = None) -> str | None:
    """Siguiente nivel tras una respuesta floja, o None. `history` = niveles ya probados en ESTA petición.
    Sin bucles: tope duro de escaladas y nunca se vuelve a un nivel ya probado ni se baja."""
    c = settings(cfg)
    probados = list(history or []) + [level]
    tope = min(int(c["max_escalations"]), _HARD_MAX_ESCALATIONS)
    if response_confidence >= c["response_low_confidence"] or len(probados) - 1 >= tope:
        return None
    i = LEVELS.index(level)
    for sig in LEVELS[i + 1:]:
        if sig not in probados and (not available or sig in available):
            return sig
    return None


def plan_target(prompt: str, *, level: str, model_by_level: dict[str, str], is_remote: Callable[[str], bool],
                tokens: int | None = None, cfg: dict | None = None, sensitivity_level: int | None = None,
                remote_ids: set[str] | None = None) -> dict:
    """Modelo concreto para el nivel elegido, aplicando la regla de privacidad.

    - Contenido S3 → solo modelos locales (si el del nivel es remoto, el local más cercano; si no hay, error de
      privacidad: nunca un remoto «porque es más barato»).
    - Documento largo + `long_context.enabled` + proveedor remoto confirmado (en `remote_ids`) + contenido no S3 →
      el modelo de contexto largo.
    """
    if sensitivity_level is None:
        from app.providers.sensitivity import classify
        sensitivity_level = classify(prompt).level
    c = settings(cfg)
    lc = c["long_context"]
    tokens = tokens if tokens is not None else max(1, len(prompt or "") // 4)
    razones: list[str] = []
    destino = str(lc.get("model") or "")
    pid = destino.split("/", 1)[0] if "/" in destino else ""
    if lc.get("enabled") and destino and tokens >= int(lc["min_tokens"]):
        if sensitivity_level >= 3:
            razones.append("documento largo pero privado (S3): se queda en local")
        elif pid not in (remote_ids or set()):
            razones.append("contexto largo sin proveedor remoto confirmado: se queda en local")
        else:
            return {"model": destino, "level": level, "remote": True,
                    "reason": f"documento largo ({tokens} tokens) → contexto largo remoto autorizado ({'S2 desensibilizado' if sensitivity_level == 2 else 'S1'})"}
    modelo = model_by_level.get(level)
    if modelo and is_remote(modelo) and sensitivity_level >= 3:
        locales = {lv: m for lv, m in model_by_level.items() if m and not is_remote(m)}
        if not locales:
            return {"model": None, "level": level, "remote": False, "error_key": "err.sensitive_local_only",
                    "reason": "contenido privado y ningún modelo local disponible"}
        i = LEVELS.index(level)
        cerca = sorted(locales, key=lambda lv: (abs(LEVELS.index(lv) - i), -LEVELS.index(lv)))[0]
        razones.append(f"privacidad: {level} es remoto y el contenido es S3 → {cerca} local")
        return {"model": locales[cerca], "level": cerca, "remote": False, "reason": " · ".join(razones)}
    return {"model": modelo, "level": level, "remote": bool(modelo and is_remote(modelo)),
            "reason": " · ".join(razones) or "modelo del nivel"}
