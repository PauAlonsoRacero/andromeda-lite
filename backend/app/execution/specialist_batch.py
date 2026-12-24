"""executor_multi.py — ejecución de VARIOS especialistas a la vez o en cadena (solo Pro; Lite = una IA cada vez).

Separado de `executor.py` (18/Fase 14.8) para que el instalable de Lite pueda excluirlo (`build_desktop.spec`, PRO_ONLY).
`executor.execute_specialists` lo importa de forma perezosa y, si falta (Lite empaquetado), ejecuta solo el primer especialista."""
import asyncio
import logging

from app.core.executor import _call_specialist
from app.models.schemas import SpecialistProfile

logger = logging.getLogger("andromeda.executor")


async def _execute_parallel(
    specialists: list[SpecialistProfile],
    prompt: str,
    config: dict,
) -> list[dict]:
    """
    Ejecuta todos los especialistas simultáneamente con asyncio.gather.

    asyncio.gather() lanza todas las coroutines a la vez y espera
    a que TODAS terminen. La latencia total es la del más lento, no la suma.

    return_exceptions=True asegura que si un especialista falla,
    los demás continúan — no se cancela todo.
    """
    logger.debug(f"Ejecutando {len(specialists)} especialistas en PARALELO")

    # Crear una tarea por especialista
    tasks = [
        _call_specialist(specialist, prompt, config)
        for specialist in specialists
    ]

    # Lanzar todas a la vez — paralelismo real en I/O
    raw_results = await asyncio.gather(*tasks, return_exceptions=True)

    # Procesar los resultados — convertir excepciones en errores estructurados
    results = []
    for specialist, result in zip(specialists, raw_results, strict=True):
        if isinstance(result, Exception):
            # El especialista falló — registrar el error pero no crashear
            logger.error(
                f"Especialista '{specialist.id}' falló con excepción: {result}"
            )
            results.append({
                "specialist_id": specialist.id,
                "model_name": specialist.model_name,
                "content": "",
                "latency_ms": 0.0,
                "success": False,
                "error": str(result),
            })
        else:
            results.append(result)

    successful = sum(1 for r in results if r["success"])
    logger.info(
        f"Ejecución paralela completada: {successful}/{len(specialists)} exitosos. "
        f"Latencias: {[r['specialist_id']+'='+str(round(r['latency_ms']))+'ms' for r in results]}"
    )

    return results


async def _execute_chain(
    specialists: list[SpecialistProfile],
    prompt: str,
    config: dict,
) -> list[dict]:
    """
    Ejecuta los especialistas en SERIE, pasando el output de cada uno
    como contexto adicional al siguiente.

    Útil para pipelines donde el segundo especialista necesita
    ver el output del primero para mejorar o verificar.

    Estructura del prompt encadenado:
      Prompt original + "Contexto del especialista anterior: {output_anterior}"
    """
    logger.debug(f"Ejecutando {len(specialists)} especialistas en CADENA (serie)")

    results = []
    accumulated_context = ""

    for i, specialist in enumerate(specialists):
        # Si no es el primer especialista, incluir el output del anterior como contexto
        if accumulated_context:
            chained_prompt = (
                f"{prompt}\n\n"
                f"--- Contexto del análisis anterior ---\n"
                f"{accumulated_context}\n"
                f"--- Fin del contexto ---\n\n"
                f"Teniendo en cuenta el análisis anterior, responde al prompt original."
            )
        else:
            chained_prompt = prompt

        result = await _call_specialist(specialist, chained_prompt, config)
        results.append(result)

        # Acumular el contexto para el siguiente especialista
        if result["success"] and result["content"]:
            accumulated_context = (
                f"[{specialist.name}]: {result['content'][:1000]}"  # Limitar para no exceder contexto
            )
            if len(result["content"]) > 1000:
                accumulated_context += "... [truncado]"

        logger.debug(f"Cadena paso {i+1}/{len(specialists)}: {specialist.id} → success={result['success']}")

    return results
