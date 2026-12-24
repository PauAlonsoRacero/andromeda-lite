"""escalation.py — escalera lineal de modelos (Fase 15.8a): SUGERIR subir UN escalón entre turnos. No carga nada por sí sola.

Lite = una IA cada vez. Si una tarea no salió por falta de potencia, la interfaz ofrece pasar al siguiente escalón INSTALADO del catálogo
y, si la persona acepta, descarga el modelo anterior (un solo modelo residente). Heurística determinista y explicable; APAGADA por defecto
(ANDROMEDA_SUGGEST_ESCALATION=1) hasta medir con un banco real cuántas sugerencias aciertan. Sin clasificador entrenado ni varios modelos a la vez.
15.8b (ANDROMEDA_AUTO_ESCALATE=1, apagada, independiente de la sugerencia): si el primer intento se atascó y NO modificó nada
(solo herramientas de solo lectura), se repite UNA vez con el siguiente escalón; nunca más de uno, nunca tras cambios, nunca en incógnito."""
from __future__ import annotations

import os

from app.core.linear_orchestrator import LEVELS

STUCK_STOPS = frozenset({"loop", "tool_errors"})        # el bucle no avanza: puede faltar potencia (hipótesis)


def enabled() -> bool:
    return os.environ.get("ANDROMEDA_SUGGEST_ESCALATION", "").strip().lower() in ("1", "true", "yes", "on")


def auto_enabled() -> bool:
    return os.environ.get("ANDROMEDA_AUTO_ESCALATE", "").strip().lower() in ("1", "true", "yes", "on")


def can_retry(*, mutated: bool, incognito: bool, already: bool) -> bool:
    """Reintento automático permitido: solo una vez, sin cambios previos y fuera de incógnito."""
    return auto_enabled() and not mutated and not incognito and not already


def level_of(model: str, models_by_level: dict[str, str]) -> str | None:
    return next((lv for lv in LEVELS if models_by_level.get(lv) == model), None)


def suggest(*, model: str, models_by_level: dict[str, str], installed: set[str] | list[str] | None,
            stop_reason: str | None = None, claims_unverified: int = 0) -> dict | None:
    """Devuelve {from_model, to_model, from_level, to_level, reason} o None. Sube SOLO un escalón (el siguiente con modelo instalado)."""
    if stop_reason not in STUCK_STOPS and not claims_unverified:
        return None
    cur = level_of(model, models_by_level)
    if cur is None:
        return None
    ins = set(installed or [])
    for lv in LEVELS[LEVELS.index(cur) + 1:]:
        m = models_by_level.get(lv)
        if m and m != model and (not ins or m in ins):
            return {"from_model": model, "to_model": m, "from_level": cur, "to_level": lv,
                    "reason": "stuck" if stop_reason in STUCK_STOPS else "unverified"}
    return None


def models_by_level(registry) -> dict[str, str]:
    """Catálogo del especialista generalista: nivel → modelo (best effort; {} si no hay registro)."""
    try:
        tiers = next(iter(getattr(registry, "_tiers", {}).values()), None)
        return {lv: getattr(getattr(tiers, lv, None), "model_name", None) for lv in LEVELS if getattr(getattr(tiers, lv, None), "model_name", None)}
    except Exception:                                                  # noqa: BLE001
        return {}


# ── Adenda 4 · DC-06: cascada pequeño -> mayor local solo donde lo medido muestra ahorro sin pérdida (APAGADA por defecto) ──
def cascada_permitida(segmento: str, informe_cascada: dict | None) -> bool:
    """True solo si ANDROMEDA_DECISION_GUARANTEES está activo y la medición del segmento (decision_guarantees.cascada_por_segmento)
    marca ``activa``: umbral certificado + ahorro de cómputo + sin pérdida de precisión. Sin medición o sin umbral: nunca."""
    if os.environ.get("ANDROMEDA_DECISION_GUARANTEES", "").strip().lower() not in ("1", "true", "yes", "on"):
        return False
    ev = (informe_cascada or {}).get(segmento)
    return bool(ev and ev.get("activa"))


# ── 15-dic · subir la POTENCIA del MISMO modelo antes que cambiar de modelo ──────────────────────────────────────────────
# Como «Opus en high / Sonnet en low»: el mismo LLM con más contexto (context/ctx_policy) y/o más razonamiento (core/reasoning).
# Solo SUGIERE (la persona decide) y solo si el nivel siguiente aporta algo medible para ese modelo en esta máquina: más num_ctx
# que CABE (kv_budget) o un razonamiento más profundo. Encendida por defecto (no ejecuta nada); ANDROMEDA_SUGGEST_POWER=0 la apaga.
# Umbrales HIPÓTESIS (no medidos): calibrarlos con trazas reales de cuántas sugerencias se aceptan y ayudan.
CONTEXT_RATIO = 0.80                                   # el prompt ocupó ≥80 % de la ventana: va justo de contexto
POWER_REASONS = ("context", "stuck", "unverified", "complex")
_THINK_RANK = {"low": 1, "medium": 2, "high": 3}


def power_enabled() -> bool:
    return os.environ.get("ANDROMEDA_SUGGEST_POWER", "").strip().lower() not in ("0", "false", "no", "off")


def _lv(level: str | None) -> str:
    return level if level in LEVELS else "mid"          # sin nivel (agente sin «power», modelo forzado): «mid» nominal


def turn_max_level(config: dict) -> str | None:
    """Tope de nivel del turno: el que calculó el chat con la memoria real o, si no viene, el del tier del equipo."""
    return config.get("hardware_max_level") or {1: "low", 2: "mid", 3: "high", 4: "ultra"}.get(config.get("hardware_tier"))


def next_level(level: str | None, hardware_max_level: str | None = None) -> str | None:
    """Nivel siguiente (uno solo), sin pasar del tope del hardware. None si ya está arriba."""
    i = LEVELS.index(_lv(level)) + 1
    tope = LEVELS.index(hardware_max_level) if hardware_max_level in LEVELS else len(LEVELS) - 1
    return LEVELS[i] if i <= tope else None


def power_reason(*, level: str | None, prompt: str = "", compactions: int = 0, compaction_limit: bool = False,
                 truncated: bool = False, prompt_tokens: int | None = None, num_ctx: int | None = None,
                 stop_reason: str | None = None, claims_unverified: int = 0) -> str | None:
    """Por qué convendría más potencia, por prioridad: contexto > atasco > sin verificar > complejidad. None = no hace falta."""
    if compactions or compaction_limit or truncated or (prompt_tokens and num_ctx and prompt_tokens >= CONTEXT_RATIO * num_ctx):
        return "context"
    if stop_reason in STUCK_STOPS:
        return "stuck"
    if claims_unverified:
        return "unverified"
    if stop_reason == "rounds":                         # se acabaron las rondas: el encargo es más grande que el nivel
        return "complex"
    if prompt:
        from app.core.linear_orchestrator import estimate_level
        if LEVELS.index(estimate_level(prompt)) > LEVELS.index(_lv(level)):
            return "complex"
    return None


def _think_rank(v) -> int:
    if v is True:
        return 2
    return _THINK_RANK.get(v, 0) if isinstance(v, str) else 0


def power_gain(model: str, level: str | None, to_level: str, *, memory_gb: float, model_max_ctx: int | None = None,
               fit_ctx: int | None = None) -> dict:
    """Qué cambia para ESTE modelo al pasar de `level` a `to_level`: contexto (ctx_policy) y razonamiento (reasoning)."""
    from app.context import ctx_policy
    from app.providers import reasoning
    t0, t1 = reasoning.think_option(model, _lv(level)), reasoning.think_option(model, to_level)
    c0 = ctx_policy.choose(model, _lv(level), memory_gb, model_max_ctx=model_max_ctx, fit_ctx=fit_ctx, thinking=bool(t0))
    c1 = ctx_policy.choose(model, to_level, memory_gb, model_max_ctx=model_max_ctx, fit_ctx=fit_ctx, thinking=bool(t1))
    return {"num_ctx_from": c0["num_ctx"], "num_ctx_to": c1["num_ctx"], "think_from": t0, "think_to": t1}


def suggest_power(*, model: str, level: str | None, memory_gb: float, model_max_ctx: int | None = None,
                  fit_ctx: int | None = None, hardware_max_level: str | None = None, prompt: str = "", compactions: int = 0,
                  compaction_limit: bool = False, truncated: bool = False, prompt_tokens: int | None = None,
                  num_ctx: int | None = None, stop_reason: str | None = None, claims_unverified: int = 0) -> dict | None:
    """{model, from_level, to_level, reason, num_ctx_from, num_ctx_to, think_from, think_to} o None.

    `num_ctx` es el contexto que se usó de verdad en el turno (si se conoce). Por motivo «context» solo se sugiere si el nivel
    siguiente da MÁS contexto; por los demás basta con más contexto o un razonamiento más profundo."""
    if not model or not power_enabled():
        return None
    reason = power_reason(level=level, prompt=prompt, compactions=compactions, compaction_limit=compaction_limit,
                          truncated=truncated, prompt_tokens=prompt_tokens, num_ctx=num_ctx, stop_reason=stop_reason,
                          claims_unverified=claims_unverified)
    to = next_level(level, hardware_max_level) if reason else None
    if not to:
        return None
    g = power_gain(model, level, to, memory_gb=memory_gb, model_max_ctx=model_max_ctx, fit_ctx=fit_ctx)
    desde = max(int(num_ctx or 0), int(g["num_ctx_from"]))
    mas_ctx = g["num_ctx_to"] > desde
    mas_razon = _think_rank(g["think_to"]) > _think_rank(g["think_from"])
    if (reason == "context" and not mas_ctx) or not (mas_ctx or mas_razon):
        return None
    return {"model": model, "from_level": _lv(level), "to_level": to, "reason": reason,
            "num_ctx_from": desde, "num_ctx_to": max(desde, g["num_ctx_to"]), "think_from": g["think_from"], "think_to": g["think_to"]}
