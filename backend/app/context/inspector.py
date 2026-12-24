"""context/inspector.py — NEW-119: inspector y presupuesto de contexto (sobre lo que ya mide el bucle).

No mide nada nuevo: lee el informe por capas de `context/layers.py` (lo que `AgentLoop._fit` guarda en `ctx.extra["context_stats"]`) y la
última medición de Ollama (`ctx.extra["context_usage"]`, de `_record_usage`). Añade:
  · desglose por capa que SUMA el total (`used` = Σ capas; si no cuadra, se dice, no se maquilla);
  · aviso de truncado silencioso: `prompt_eval_count` de Ollama contra `num_ctx` (mismo criterio que `meter.truncation_suspected`) y
    estimación > num_ctx con un recuento real menor (Ollama recortó sin error);
  · aviso al acercarse al contexto real del runtime (num_ctx efectivo, no el nominal del modelo);
  · petición cruda inspeccionable y REDACTADA (mismo detector que «compartir»), solo para el ámbito (conversación/proyecto) que la creó;
  · acciones fijar / quitar / colapsar sobre los mensajes: las piezas protegidas (sistema, fijadas, último mensaje del usuario) solo se
    quitan o colapsan con permiso explícito;
  · herramienta de SOLO LECTURA `context_stats` para que el modelo consulte su uso (cifras, nunca contenido).
"""
from __future__ import annotations

import copy

from app.context.meter import truncation_suspected

NEAR_LIMIT = 0.85                   # misma cifra que el aviso de core/budget.ContextBudget (saturación > 0,85)
ACTIONS = ("pin", "unpin", "remove", "collapse")
COLLAPSED = "[colapsado por el usuario: {n} caracteres fuera del contexto]"


class ScopeError(PermissionError):
    """El inspector se pidió desde otro ámbito (otra conversación/proyecto o incógnito ajeno)."""


class NeedsApproval(PermissionError):
    """Quitar o colapsar una pieza protegida requiere permiso explícito."""


def _warnings(num_ctx: int, used: int, reserve: int, usage: dict | None, base: list[str]) -> list[dict]:
    out = [{"key": "layers", "text": w} for w in base]
    if num_ctx and used + reserve >= NEAR_LIMIT * num_ctx:
        out.append({"key": "near_limit", "text": f"El contexto va al {round(100 * (used + reserve) / num_ctx)} % de num_ctx={num_ctx} "
                                                 "(incluida la reserva de respuesta)."})
    u = usage or {}
    pec, nctx = u.get("prompt_eval_count"), u.get("num_ctx") or num_ctx
    if truncation_suspected(pec, nctx):
        out.append({"key": "truncated", "text": f"Ollama evaluó {pec} tokens con num_ctx={nctx}: el prompt llegó al tope y pudo "
                                                "truncarse sin error. Reduce capas o sube num_ctx."})
    elif pec and nctx and used > nctx and pec < used:
        out.append({"key": "truncated", "text": f"Se estimaron {used} tokens pero Ollama solo evaluó {pec} (num_ctx={nctx}): "
                                                "recorte silencioso probable."})
    return out


def inspect(stats: dict | None, usage: dict | None = None, *, pins: set[int] | None = None) -> dict:
    """Vista del contexto: capas (en el orden de layers.py), total, reserva, libre y avisos. Solo cifras: sin contenido."""
    s = stats or {}
    num_ctx = int(s.get("num_ctx") or 0)
    capas = [{"layer": c.get("name"), "tokens": int(c.get("tokens_after") or 0), "before": int(c.get("tokens_before") or 0),
              "cap": c.get("cap"), "trimmed": bool(c.get("trimmed")), "over_budget": bool(c.get("over_budget"))}
             for c in s.get("layers") or []]
    total = sum(c["tokens"] for c in capas)
    reserve = int(s.get("reserve") or 0)
    used = int(s.get("used") if s.get("used") is not None else total)
    avisos = _warnings(num_ctx, used, reserve, usage, list(s.get("warnings") or []))
    if used != total:                                                   # nunca debería pasar: si pasa, se enseña
        avisos.append({"key": "sum_mismatch", "text": f"Las capas suman {total} y el total informado es {used}."})
    u = usage or {}
    return {"num_ctx": num_ctx or None, "layers": capas, "total": total, "used": used, "reserve": reserve,
            "free": (num_ctx - used - reserve) if num_ctx else None, "warnings": avisos,
            "measured": {k: u.get(k) for k in ("prompt_eval_count", "eval_count", "num_ctx") if u.get(k) is not None} or None,
            "pinned": sorted(pins or ()), "estimator": "ContextMeter.estimate (calibrado con prompt_eval_count)"}


def check_scope(owner: dict | None, viewer: dict | None) -> None:
    """La vista solo se sirve al MISMO ámbito: misma conversación (y proyecto si lo hay). Incógnito no se comparte con nadie más."""
    o, v = owner or {}, viewer or {}
    for k in ("conv_id", "project_id"):
        if o.get(k) and o.get(k) != v.get(k):
            raise ScopeError(f"el contexto pertenece a otro ámbito ({k})")
    if o.get("incognito") and not v.get("incognito"):
        raise ScopeError("el contexto es de una sesión de incógnito")


def raw_request(messages: list[dict], tools: list[dict] | None = None) -> dict:
    """Petición cruda tal como se enviaría, con secretos, correos y rutas de usuario enmascarados. La entrada no se muta."""
    from app.code.session_tools import redact_value
    msgs, n1 = redact_value(copy.deepcopy([{k: m.get(k) for k in ("role", "content", "name", "tool_calls") if k in m} for m in messages]))
    tl, n2 = redact_value(copy.deepcopy(tools or []))
    return {"messages": msgs, "tools": tl, "redacted": n1 + n2}


def protected(messages: list[dict], i: int, pins: set[int]) -> bool:
    if i in pins or messages[i].get("role") == "system":
        return True
    ult_user = max((k for k, m in enumerate(messages) if m.get("role") == "user"), default=-1)
    return i == ult_user


def apply_action(messages: list[dict], action: str, index: int, *, pins: set[int] | None = None,
                 approved: bool = False) -> tuple[list[dict], set[int]]:
    """Devuelve (mensajes nuevos, fijados nuevos). No muta la entrada. Quitar/colapsar algo protegido sin `approved` → NeedsApproval."""
    if action not in ACTIONS:
        raise ValueError(f"acción desconocida: {action}")
    pins = set(pins or ())
    if not 0 <= index < len(messages):
        raise IndexError(index)
    msgs = [dict(m) for m in messages]
    if action == "pin":
        return msgs, pins | {index}
    if action == "unpin":
        return msgs, pins - {index}
    if protected(msgs, index, pins) and not approved:
        raise NeedsApproval(f"la pieza {index} está protegida ({msgs[index].get('role')}"
                            f"{', fijada' if index in pins else ''}): quitarla o colapsarla requiere permiso")
    if action == "collapse":
        msgs[index]["content"] = COLLAPSED.format(n=len(str(msgs[index].get("content") or "")))
        return msgs, pins
    del msgs[index]
    nuevos = {p - (p > index) for p in pins if p != index}
    return msgs, nuevos
