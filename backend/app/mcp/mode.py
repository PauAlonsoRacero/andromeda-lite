"""
mode.py — Cómo se ofrecen las herramientas al modelo en este mensaje (Fase 13 · H2/H3).

Modos (`ANDROMEDA_TOOL_MODE` o `config["tool_mode"]`):
  · `select` (por defecto): el selector unificado elige hasta k herramientas y se inyectan con su esquema.
  · `on_demand`: se anuncian solo los nombres y el modelo carga esquemas con `buscar_herramientas`.
  · `auto`: como `select`, pero si lo elegido supera el presupuesto del modelo (`tool_budget.assess`) pasa a `on_demand`.
  · `full` (POST-HAR-03): catálogo COMPLETO elegible (sin selector ni búsqueda) para comparar y como recuperación si el selector
    falla; las reglas de política de `tool_routing.yaml` (escritura/servidores excluidos) siguen aplicándose. Puede ser enorme.
El selector solo decide QUÉ se ofrece: los permisos los decide siempre core/permissions, nunca la selección.
El valor por defecto es `select` hasta que el banco de medición (eval/tools/ondemand.py) con modelos reales decida otra cosa:
la puerta de decisión del prompt exige ganar en éxito sin empeorar pass^3, y eso NO se ha medido aquí.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from collections import OrderedDict

MODES = ("select", "on_demand", "auto", "full")


def configured_mode(config: dict | None = None) -> str:
    m = str((config or {}).get("tool_mode") or os.environ.get("ANDROMEDA_TOOL_MODE") or "select").lower()
    return m if m in MODES else "select"


def plan(all_tools, user_prompt: str, model: str, *, mode: str = "select", num_ctx: int | None = None):
    """(modo_efectivo, herramientas_con_esquema, DeferredToolbox|None). Lista vacía + None = sin herramientas."""
    from app.mcp import tool_budget as tb
    from app.mcp import tool_select as ts
    from app.mcp.deferred import DeferredToolbox
    params_b = tb.parse_params_b(model)
    if mode == "full":
        completo = ts.eligible(all_tools, user_prompt, ts.load_routing())
        return "full", completo, None
    selected = ts.select(all_tools, user_prompt, params_b=params_b)
    if mode == "select" or not selected:
        return "select", selected, None
    if mode == "auto":
        a = tb.assess(selected, num_ctx=num_ctx, params_b=params_b)
        if not a["suggest_search"]:
            return "select", selected, None
    return "on_demand", [], DeferredToolbox(all_tools, user_prompt)


# ── AND-84: conjunto de herramientas fijo por sesión ───────────────────────────────────────────────────────────────
# Clave = sesión + modo pedido + versión de prompt/política. Mientras no cambie, `plan_for_session` devuelve SIEMPRE el mismo
# conjunto (mismo orden, mismos esquemas): el prefijo de herramientas es idéntico en bytes entre turnos. Cambiar de modo o de
# versión crea un PUNTO DE RUPTURA declarado (se registra en `breaks` y en andromeda_toolset_break_total). Una herramienta nueva
# (conector que se conecta a mitad de sesión) no se inserta: queda en `pending_new` hasta la siguiente frontera (en `on_demand`
# se vuelve buscable vía `DeferredToolbox.add_late`, sin tocar el anuncio estable). Sin `session_id` → comportamiento anterior.
# Límite conocido: la selección se congela con el PRIMER mensaje que produce herramientas; no se re-selecciona por mensaje
# (esa es la intención del contrato). Una selección vacía no se congela (no hay prefijo de herramientas que proteger).
_LOCK = threading.Lock()
_SESSIONS: OrderedDict[str, dict] = OrderedDict()
MAX_SESSIONS = 200


def freeze_enabled(config: dict | None = None) -> bool:
    v = (config or {}).get("toolset_freeze")
    if v is None:
        v = os.environ.get("ANDROMEDA_TOOLSET_FREEZE", "1")
    return str(v).strip().lower() not in ("0", "false", "off", "no")


def policy_fingerprint() -> str:
    """Huella de la política que condiciona qué herramientas son elegibles (tool_routing.yaml) + versión del prompt."""
    from app.providers.prefix_telemetry import version_tag
    from app.mcp import tool_select as ts
    try:
        cfg = json.dumps(ts.load_routing(), sort_keys=True, default=str)
    except Exception:                                   # noqa: BLE001 — sin política legible: huella fija, no se rompe el turno
        cfg = ""
    return version_tag(hashlib.sha256(cfg.encode("utf-8")).hexdigest()[:12])


def _declare_break(sid: str, reason: str, prev: str | None, new: str) -> dict:
    from app.providers.prefix_telemetry import record_toolset_break
    record_toolset_break(reason)
    return {"reason": reason, "from": prev, "to": new}


def session_state(session_id: str) -> dict | None:
    """Estado observable (para tests/diagnóstico): modo, versión, nombres congelados, nuevas pendientes y rupturas."""
    with _LOCK:
        e = _SESSIONS.get(session_id)
        return None if e is None else {"mode": e["mode"], "effective_mode": e["effective"], "version": e["version"],
                                       "names": list(e["names"]), "pending_new": sorted(e["pending_new"]),
                                       "breaks": list(e["breaks"])}


def end_session(session_id: str) -> None:
    with _LOCK:
        _SESSIONS.pop(session_id, None)


def plan_for_session(all_tools, user_prompt: str, model: str, *, mode: str = "select", num_ctx: int | None = None,
                     session_id: str | None = None, config: dict | None = None):
    """Como `plan`, pero con el conjunto fijo por sesión. Mismo retorno: (modo_efectivo, herramientas, DeferredToolbox|None)."""
    if not session_id or not freeze_enabled(config):
        return plan(all_tools, user_prompt, model, mode=mode, num_ctx=num_ctx)
    ver = policy_fingerprint()
    by_name = {getattr(t, "name", ""): t for t in all_tools or []}
    brk = None
    with _LOCK:
        e = _SESSIONS.get(session_id)
        if e is not None:
            _SESSIONS.move_to_end(session_id)
            if e["mode"] != mode:
                brk = _declare_break(session_id, "mode_change", e["mode"], mode)
            elif e["version"] != ver:
                brk = _declare_break(session_id, "policy_change", e["version"], ver)
            if brk:
                e["breaks"].append(brk)
                _SESSIONS.pop(session_id, None)
                prev_breaks = e["breaks"]
                e = None
        else:
            prev_breaks = []
    if e is None:
        eff, tools, box = plan(all_tools, user_prompt, model, mode=mode, num_ctx=num_ctx)
        if not tools and box is None:                       # nada que congelar
            return eff, tools, box
        with _LOCK:
            _SESSIONS[session_id] = {"mode": mode, "version": ver, "effective": eff, "names": sorted(t.name for t in tools) if box is None else [],
                                     "catalog": frozenset(by_name), "box": box, "pending_new": set(), "breaks": prev_breaks}
            while len(_SESSIONS) > MAX_SESSIONS:
                _SESSIONS.popitem(last=False)
        if box is None:
            tools = sorted(tools, key=lambda t: t.name)     # orden determinista: no depende de la relevancia del mensaje
        return eff, tools, box
    nuevas = sorted(set(by_name) - e["catalog"])
    with _LOCK:
        e["pending_new"] = set(nuevas)
    box = e["box"]
    if box is not None:
        box.new_turn()                                      # presupuesto de argumentos inválidos por turno, no por sesión
        added = box.add_late([by_name[n] for n in nuevas], user_prompt)
        with _LOCK:
            e["catalog"] = e["catalog"] | frozenset(added)
            e["pending_new"] -= set(added)
        return e["effective"], [], box
    return e["effective"], [by_name[n] for n in e["names"] if n in by_name], None
