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


def apply_payload(payload: dict, budget: dict, *, dynamic: bool) -> None:
    from app.providers import gen_limits
    from app.providers.load_profile import PROFILES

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
