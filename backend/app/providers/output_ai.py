"""
output_ai.py — Etapa 4 del pipeline: la IA de salida.

Toma el resultado de la fusión (etapa 3) y hace una pasada final que:
  - unifica el tono y el estilo (varias IAs suenan distinto),
  - elimina redundancias y contradicciones entre las respuestas,
  - asegura que responde exactamente a lo que el usuario preguntó,
  - entrega un texto final limpio y coherente.

Solo se ejecuta cuando hubo 2+ IAs (decisión del orquestador). Si la IA de
salida falla o no responde, se devuelve el texto fusionado tal cual (nunca
deja al usuario sin respuesta).

NOTA: en Andromeda Lite este módulo no llega a ejecutarse, porque la IA de
salida solo tiene sentido cuando responden 2+ modelos y Lite usa uno solo.
streaming.py ya acepta `use_output_ai`/`output_model`, así que la edición Pro
lo activa sin tocar el pipeline. No es código muerto: es el punto de extensión.
"""
from __future__ import annotations

import logging
from contextlib import aclosing

from app.providers.output_filters import ThinkSplitter
from app.providers import ollama_wire

logger = logging.getLogger("andromeda.output_ai")

_OUTPUT_SYSTEM = (
    "Eres el editor final de un sistema multi-IA. Recibes borradores de varios "
    "modelos especializados sobre la misma pregunta. Produce UNA respuesta final "
    "excelente: toma lo mejor de cada borrador, corrige errores, elimina "
    "repeticiones y relleno, y organiza todo con claridad. "
    "Responde directamente a la pregunta del usuario — sin presentarte, sin decir "
    "'soy un asistente', sin meta-comentarios sobre los modelos o el proceso. "
    "Si la pregunta pide código o un documento, entrégalo completo y bien formateado "
    "en Markdown. Usa el idioma del usuario. Empieza directamente con la respuesta."
)


async def stream_polished_output(
    *,
    user_prompt: str,
    fused_content: str,
    output_model: str,
    ollama_url: str,
    timeout: float = 90.0,
    max_tokens: int = 3000,
):
    """
    Variante en streaming: emite el texto pulido token a token.
    Yields (token, done). Si falla, emite el fused_content de una vez.
    """
    if not fused_content or not fused_content.strip() or not output_model:
        yield (fused_content, True)
        return

    user_msg = (
        f"PREGUNTA DEL USUARIO:\n{user_prompt}\n\n"
        f"RESPUESTA COMBINADA DE LOS ESPECIALISTAS:\n{fused_content}\n\n"
        f"Entrega la versión final, pulida y coherente:"
    )
    emitted_any = False
    filter_ = ThinkSplitter()
    payload = {
        "model": output_model,
        "messages": [
            {"role": "system", "content": _OUTPUT_SYSTEM},
            {"role": "user", "content": user_msg},
        ],
        "options": {"temperature": 0.3, "num_predict": max_tokens or max(1024, len(user_msg))},     # pulir no alarga: su longitud es la medida
        "stream": True,
    }
    from app.providers.single_model import generation_slot

    try:
        async with generation_slot(ollama_url, output_model), ollama_wire.stream(ollama_url, payload, timeout) as response:
            response.raise_for_status()
            async with aclosing(ollama_wire.frames(response)) as frames:
                async for data in frames:
                    tok = (data.get("message") or {}).get("content", "")
                    visible, _ = filter_.feed(tok)
                    if visible:
                        emitted_any = True
                        yield visible, False
            visible, _ = filter_.flush()
            if visible:
                emitted_any = True
                yield visible, False
    except Exception as exc:
        logger.warning("IA de salida interrumpida (%s)", type(exc).__name__)
    yield ("" if emitted_any else fused_content), True
