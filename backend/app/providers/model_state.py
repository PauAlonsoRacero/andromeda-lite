"""model_state.py — MOD-04: UN solo contrato de estado del modelo para toda la interfaz.

Estados (`state`): absent · loading · ready · degraded · error.
Cada estado lleva `cause` (código estable, se traduce en la interfaz), `action` (código de la acción sugerida) y, si el
modelo se cambió solo, `switch` {from, to, reason}. NUNCA se devuelve texto crudo del proveedor: solo códigos y cifras.
Función pura: el endpoint (`routes/inference_health.py`) solo aporta los datos de /api/ps, qué hay instalado y lo último ocurrido.
"""
from __future__ import annotations

from app.providers.health import assess_ps

STATES = ("absent", "loading", "ready", "degraded", "error")
# causa → acción sugerida (códigos de interfaz `modelstate.action_<code>`)
ACTIONS = {
    "provider_down": "start_provider", "model_not_installed": "install_model", "provider_error": "retry",
    "ctx_full": "compact", "ctx_near": "compact", "partial_gpu": "smaller_model", "cpu_only": "smaller_model",
    "loading": "wait", "not_resident": "none", "ok": "none",
}
SWITCH_REASONS = ("stuck", "unverified", "memory", "manual")


def _switch(sw: dict | None) -> dict | None:
    if not sw or not sw.get("to_model"):
        return None
    reason = sw.get("reason") if sw.get("reason") in SWITCH_REASONS else "stuck"
    return {"from": sw.get("from_model") or "", "to": sw["to_model"], "reason": reason}


def _out(state: str, cause: str, model: str | None, switch, **extra) -> dict:
    return {"state": state, "cause": cause, "action": ACTIONS.get(cause, "none"), "model": model or "",
            "switch": _switch(switch), "params": extra.pop("params", {}), **extra}


def model_state(ps: dict | None, *, desired: str | None = None, installed=None, provider_error: bool = False,
                loading: bool = False, switch: dict | None = None, recent_usage=None, profiles=None,
                expect_gpu: bool = True) -> dict:
    """`ps` = JSON de /api/ps o None (sin respuesta). `provider_error` = respondió pero con fallo. `installed` = nombres o None."""
    if ps is None:
        return _out("error" if provider_error else "absent", "provider_error" if provider_error else "provider_down", desired, switch)
    ins = set(installed) if installed is not None else None
    if desired and ins is not None and desired not in ins:
        return _out("absent", "model_not_installed", desired, switch)
    a = assess_ps(ps, recent_usage=recent_usage, profiles=profiles, expect_gpu=expect_gpu)
    models = a["models"]
    m = next((x for x in models if x["model"] == desired), None) if desired else (models[0] if models else None)
    if m is None:
        if loading:
            return _out("loading", "loading", desired, switch)
        return _out("ready", "not_resident", desired, switch)       # instalado y sin cargar: se carga al primer uso
    worst = None
    for sev in ("error", "warn"):
        worst = next((w for w in m["warnings"] if w["severity"] == sev), None)
        if worst:
            break
    if worst is None:
        return _out("ready", "ok", m["model"], switch, gpu_pct=m["gpu_pct"])
    state = "error" if worst["severity"] == "error" else "degraded"
    return _out(state, worst["code"], m["model"], switch, gpu_pct=m["gpu_pct"], params=worst["params"])
