"""auto_model.py — cableado del cambio automático a un modelo compatible (core/capable_model) para `routes/agent.py`."""
from __future__ import annotations

import asyncio


async def auto_tool_model(request, base: str, model: str, msgs: list, *, model_capabilities, data_dir, auto_elegido: bool = False) -> dict | None:
    """Si `model` no sirve para herramientas, el mejor modelo instalado que sí (core/capable_model). None = no cambiar. Nunca falla la tarea.
    15-dic: si `auto_elegido` (la interfaz no fijó modelo) y la tarea es de varios pasos en un modelo pequeño, uno mayor instalado."""
    from app.providers import capable_model as cm
    if not cm.activo():
        return None
    try:
        from app.providers import model_class as mcls
        from app.models.catalog import CATALOG
        try:
            caps = await asyncio.wait_for(model_capabilities(base, model), timeout=3.0)
        except Exception:                                            # noqa: BLE001 — sin runtime: se decide con lo medido
            caps = None
        datos = mcls._load(data_dir / "model_profiles.json")
        clase = mcls.classify(model, caps, data=datos)
        reg = getattr(request.app.state, "registry", None)
        instalados = list(reg.available_models) if reg is not None else []
        vision = any(isinstance(m, dict) and (m.get("images") or (isinstance(m.get("content"), list) and any(
            isinstance(x, dict) and x.get("type") in ("image", "image_url") for x in m["content"]))) for m in msgs)
        try:
            from app.providers.hardware_limits import memory_for_models
            memoria = memory_for_models(getattr(request.app.state, "hardware", None))[0]
        except Exception:                                            # noqa: BLE001
            memoria = None
        catalogo = {m["name"].lower(): m for m in CATALOG}
        cambio = cm.elegir(model, instalados, clase_actual=clase, datos=datos, catalogo=catalogo, necesita_vision=vision, memoria_gb=memoria)
        if cambio is None and auto_elegido:                            # 15-dic: varios pasos en un modelo pequeño que eligió Andromeda
            ultimo = next((str(m.get("content", "")) for m in reversed(msgs) if isinstance(m, dict) and m.get("role") == "user"), "")
            cambio = cm.mayor_para_varios_pasos(model, instalados, prompt=ultimo, datos=datos, catalogo=catalogo,
                                                necesita_vision=vision, memoria_gb=memoria)
        return cambio
    except Exception:                                                # noqa: BLE001 — la ayuda nunca tumba el agente
        return None


async def announce(request, job, cambio: dict, unload) -> None:
    """Evento de aviso (solo metadatos), estado del cambio y descarga del modelo anterior (Lite: un solo modelo residente)."""
    if cambio is None:
        return
    job.events.append({"type": "warning", **{k: cambio[k] for k in ("key", "from", "to", "reason", "evidence", "text")}})
    request.app.state.model_switch = {"from_model": cambio["from"], "to_model": cambio["to"], "reason": "auto_multistep" if cambio.get("reason") == "varios_pasos" else "auto_tools"}
    await unload(cambio["from"])
