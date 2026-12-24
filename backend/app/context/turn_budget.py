"""Presupuesta el prompt y la salida con la misma ventana para cada superficie."""
from __future__ import annotations

import logging

from app.context import ctx_policy

logger = logging.getLogger("andromeda.context.turn_budget")


async def window(base: str, model: str, level: str | None, hardware) -> dict:
    from app.context.kv_budget import model_budget
    from app.providers.reasoning import think_option

    vram = float(getattr(hardware, "total_vram_gb", 0) or 0)
    memory = vram or float(getattr(hardware, "ram_total_gb", 0) or 0)
    budget = {}
    if model and hardware is not None:
        try:
            budget = await model_budget(base, model, vram or None)
        except (ValueError, OSError, TypeError):
            logger.debug("presupuesto KV no disponible para %s", model, exc_info=True)
    choice = ctx_policy.choose(model, level, memory, model_max_ctx=budget.get("max_ctx"), fit_ctx=budget.get("cabe_ctx"),
                               thinking=bool(level and think_option(model, level)))
    return {**choice, "model": model, "level": level, "memory_gb": memory,
            "model_max_ctx": budget.get("max_ctx"), "fit_ctx": budget.get("cabe_ctx")}


RESPUESTA_MINIMA = 1024          # tokens libres para contestar: por debajo de esto la respuesta sale cortada o vacía
SISTEMA_TOKENS = 2600            # instrucciones del sistema más largas del chat (identidad + guía de páginas web)


def con_sitio(budget: dict, prompt_tokens: int) -> dict:
    """El mismo presupuesto, con la ventana más grande si el texto no deja sitio a la respuesta (sin pasar de `limite`)."""
    ventana = int(budget["num_ctx"])
    limite = int(budget.get("limite") or ventana)
    if prompt_tokens + RESPUESTA_MINIMA <= ventana or limite <= ventana:
        return budget
    pide = prompt_tokens + max(2 * RESPUESTA_MINIMA, prompt_tokens // 4)
    nueva = min(limite, -(-pide // ctx_policy.PASO) * ctx_policy.PASO)
    return {**budget, "num_ctx": nueva, "motivo": f"{budget.get('motivo', '')}; ampliada de {ventana} para que quepa el texto"}


def ajustar(budgets: dict[str, dict], texto: str) -> dict[str, dict]:
    """`con_sitio` para cada modelo del turno, contando el texto y las instrucciones del sistema."""
    from app.providers.gen_limits import estimate_prompt_tokens
    n = estimate_prompt_tokens([{"content": texto}]) + SISTEMA_TOKENS
    return {k: con_sitio(b, n) for k, b in budgets.items()}


async def turn_windows(base: str, specialists, level: str | None, hardware, parts) -> dict[str, dict]:
    """Ventana de cada modelo del turno, con sitio para el mensaje; deja en `parts.meta` la más pequeña."""
    names = dict.fromkeys(s.model_name for s in specialists if s.model_name)
    budgets = ajustar({n: await window(base, n, level, hardware) for n in names}, parts.message)
    if budgets:
        smallest = min(budgets.values(), key=lambda b: b["num_ctx"])
        parts.meta.update(num_ctx=smallest["num_ctx"], model=smallest["model"])
    return budgets


def exceso(budgets: dict[str, dict], texto: str, mensaje: str) -> dict | None:
    """None si el turno cabe en algún modelo. Si no: {tokens, max_tokens, max_chars, parts} para avisar ANTES de enviar."""
    from app.providers.gen_limits import CHARS_PER_TOKEN, estimate_prompt_tokens
    if not budgets:
        return None
    ventana = max(max(int(b["num_ctx"]), int(b.get("limite") or 0)) for b in budgets.values())
    minimo = min(RESPUESTA_MINIMA, ventana // 4)
    sistema = min(SISTEMA_TOKENS, ventana // 3)
    if estimate_prompt_tokens([{"content": texto}]) + sistema + minimo <= ventana:
        return None
    tokens = estimate_prompt_tokens([{"content": mensaje}])
    cabe = max(256, int((ventana - sistema - minimo) * 0.8))      # margen para lo que acompaña al mensaje (memoria, historial)
    return {"tokens": tokens, "max_tokens": cabe, "max_chars": int(cabe * CHARS_PER_TOKEN), "parts": max(2, -(-tokens // cabe))}


def aviso_exceso(x: dict) -> str:
    return (f"El texto es demasiado largo para este modelo: son unos {x['tokens']} tokens y caben unos {x['max_tokens']}. "
            f"Pártelo en {x['parts']} mensajes de hasta {x['max_chars']} caracteres, o elige un modelo con más contexto.")


def chunk_exceso(x: dict, run_id: str) -> dict:
    """Final de error del streaming, con los números que enseña la interfaz."""
    return {"chunk_id": f"{run_id}-largo", "request_id": run_id, "content": "⚠️ " + aviso_exceso(x), "is_final": True,
            "metadata": {"error": True, "error_detail": "too_long", "error_kind": "too_long", "too_long": x}}


def apply_payload(payload: dict, budget: dict, *, dynamic: bool) -> None:
    from app.providers import gen_limits
    from app.providers.load_profile import PROFILES

    budget = con_sitio(budget, gen_limits.estimate_prompt_tokens(payload["messages"], payload.get("tools")))
    options = dict(payload.get("options") or {})
    model = payload["model"]
    cap = budget.get("fit_ctx")
    if cap:
        PROFILES.set_cap(model, cap)
    options["num_ctx"] = budget["num_ctx"]
    options, payload["keep_alive"] = PROFILES.apply(model, options, payload.get("keep_alive"), dynamic=dynamic)
    preferred = options.get("num_predict") or gen_limits.resolve(model)["num_predict"]
    options["num_predict"] = gen_limits.for_window(preferred, num_ctx=options["num_ctx"], messages=payload["messages"],
                                                   tools=payload.get("tools"))
    payload["options"] = options
