"""chat_record.py — Lo que el chat aporta a las analíticas: el uso medido por Ollama y los turnos que fallan.

Solo tiempos y recuentos, nunca contenido. En incógnito no se llama. Medir nunca rompe una respuesta: los fallos se anotan en el log.
"""
from __future__ import annotations

import logging
import uuid

logger = logging.getLogger("andromeda.metrics.chat")


def record_usage(meter, meta: dict, num_ctx: int | None) -> bool:
    """Guarda en context_metrics.db la medición de la respuesta (antes solo la guardaba el agente). True si se guardó."""
    try:
        from app.context.meter import usage_from_ollama
        # prompt_chars=0: el chat no conoce los caracteres exactos enviados, así que esta muestra no recalibra el estimador.
        u = usage_from_ollama(str(meta.get("model_used") or ""), int(num_ctx or 0), 0, "", meta.get("usage") or {})
        if u is None:
            return False
        u.total_ms = u.total_ms or float(meta.get("latency_ms") or 0)
        meter.record(u)
        return True
    except Exception as exc:                                    # noqa: BLE001
        logger.warning("uso del chat sin registrar: %s", exc)
        return False


async def record_failure(state, strategy: str | None) -> None:
    """Un turno del chat que acabó en error cuenta como fallo. Antes no se guardaba y la tasa de error salía siempre a 0."""
    try:
        from app.models.schemas import TraceRecord
        rid = str(uuid.uuid4())
        state.metrics.record(rid, {"success": False, "strategy": strategy or "auto"})
        store = getattr(state, "store", None)
        if store is not None:
            await store.save(TraceRecord(request_id=rid, prompt_preview="", strategy=strategy or "auto",
                                         strategy_effective=strategy or "auto", latency_ms=0, success=False))
    except Exception as exc:                                    # noqa: BLE001
        logger.warning("fallo del chat sin registrar: %s", exc)
