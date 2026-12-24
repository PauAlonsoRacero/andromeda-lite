"""Dos propuestas independientes de Code, con autorización conjunta y copias distintas."""

from __future__ import annotations

import asyncio
import os
import unicodedata
import uuid

from app.agent import isolated_ws
from app.harness import subagents as sa
from app.harness.subagent_tool import MAX_TASK_CHARS, bound
from app.execution.tools import ToolError


RETRY_NOTE = (
    "\n\nREINTENTO: tu intento anterior terminó sin modificar ningún archivo de la copia y la tarea exige un cambio. "
    "Lee de nuevo el archivo indicado completo, localiza la línea que todavía contradice el requisito (revisa también "
    "constantes, operadores y valores de retorno, no solo la primera coincidencia) y aplica el cambio mínimo con edit_file."
)


def retry_task(task, summary):
    """C3: segundo intento para un editor que terminó sin cambios. El resumen anterior va acotado y como dato."""
    previo = " ".join(str(summary or "").split())[:240]
    nota = RETRY_NOTE + (f" Tu resumen anterior (dato): «{previo}»." if previo else "")
    return task[: max(0, MAX_TASK_CHARS - len(nota))] + nota


def _key(path):
    # Comparación conservadora para macOS y Windows.
    return unicodedata.normalize("NFC", path).casefold()


async def run_pair(first, second, inputs, *, chat, on_event, batch=None, exports=None, keep_calls=0, **kw):
    """El llamador ya ha autorizado los argumentos completos y conserva el candado del equipo."""
    spec = kw["specs"].get("editor")
    if not spec or not spec.writes or spec.source != "builtin" or not kw["registry"].get("apply_patch"):
        raise ToolError("El trabajo en paralelo requiere el editor integrado de Andromeda Code.")
    if not all(isinstance(t, str) and t.strip() and len(t) <= MAX_TASK_CHARS for t in (first, second)):
        raise ToolError("Se necesitan dos tareas concretas de hasta 2000 caracteres.")
    if first.strip() == second.strip():
        raise ToolError("Las dos tareas deben ser distintas e independientes.")
    remaining = kw["budget"].explain()
    free = remaining["available_tokens"]
    if remaining["calls_available"] < 2 or (free is not None and free < 2 * spec.max_output_tokens):
        raise ToolError("No queda cuota para dos subagentes.")
    offset = len(batch) if batch is not None else 0
    total = 4 if batch is not None else 2
    ceiling = free // (total - offset) if free is not None else None
    generation = asyncio.Lock()
    snapshots = [{}, {}]
    pair_id = uuid.uuid4().hex[:12]
    # C3: llamadas de sobra para reintentar a un editor que terminó sin cambios, sin quitar las de la etapa siguiente.
    # Opcional (ANDROMEDA_EDITOR_RETRY=1): con Gemma 4 12B no recuperó el caso real medido y encareció el turno.
    spare = [max(0, remaining["calls_available"] - 2 - keep_calls)]

    async def work(index, task):
        def event(ev):
            on_event({**ev, "child_id": f"{pair_id}-{index}", "part": index + offset, "parts": total})

        async def once(text):
            return await sa.run_subagent(
                "editor",
                text,
                inputs,
                chat=chat,
                turn=generation,
                reservation_limit=ceiling,
                originals=snapshots[index - 1],
                export=exports[index - 1] if exports is not None else None,
                on_event=event,
                **kw,
            )

        result = await once(task)
        cancel = kw.get("cancel")
        if (not result.get("stop") and not result.get("changes") and spare[0] > 0
                and not (cancel is not None and cancel.is_set())
                and os.environ.get("ANDROMEDA_EDITOR_RETRY") == "1"):
            spare[0] -= 1
            event({"type": "subagent_retry", "name": "editor", "reason": "no_changes"})
            try:
                result = await once(retry_task(task, result.get("summary")))
            except sa.SubagentError:
                pass                                      # sin cupo: se conserva el primer resultado y falla con su motivo
        return result

    if os.environ.get("ANDROMEDA_CODE_WORKERS") == "1":
        results = [await work(i, t) for i, t in enumerate((first, second), 1)]
    else:
        jobs = [asyncio.create_task(work(i, t)) for i, t in enumerate((first, second), 1)]
        try:
            results = await asyncio.gather(*jobs)
        finally:
            for job in jobs:
                if not job.done():
                    job.cancel()
            await asyncio.gather(*jobs, return_exceptions=True)

    paths = set()
    for result in results:
        if result.get("stop") == "syntax_error":
            raise ToolError(result["summary"])
        if result.get("stop") or not result.get("changes"):
            raise ToolError("Propuesta incompleta. Revisa cada tarea por separado antes de integrar.")
        for change in result["changes"]:
            key = _key(change["path"])
            if key in paths or change.get("conflict"):
                raise ToolError("Conflicto entre las propuestas o con el original. No se integró ningún archivo.")
            paths.add(key)

    def still_current():
        root = kw["ctx"].workspace.root.resolve()
        return all(
            isolated_ws.unchanged(root, path, digest) for snapshot in snapshots for path, digest in snapshot.items()
        )

    if not await asyncio.to_thread(still_current):
        raise ToolError("El original cambió durante la segunda propuesta. Vuelve a leer los archivos.")
    if batch is not None:
        batch.extend(zip(results, snapshots, strict=True))
        return
    proposals = "\n\n".join(f"Propuesta {i}/2\n{sa.as_data(bound(r))}" for i, r in enumerate(results, 1))
    return proposals + "\n[Fin de las propuestas. Si se pidió solo revisión o resumen, termina sin editar el proyecto.]"


async def run_four(tasks, inputs, **options):
    """Dos tandas de dos. Solo se comparten propuestas acotadas como datos."""
    if (
        len(tasks) != 4
        or not all(isinstance(t, str) and t.strip() and len(t) <= MAX_TASK_CHARS for t in tasks)
        or len({t.strip().casefold() for t in tasks}) != 4
    ):
        raise ToolError("Se necesitan cuatro tareas distintas y completas.")
    remaining = options["budget"].explain()
    free = remaining["available_tokens"]
    spec = options["specs"].get("editor")
    if not spec or remaining["calls_available"] < 4 or (free is not None and free < 4 * spec.max_output_tokens):
        raise ToolError("Sin cuota para cuatro editores. No se inició el equipo.")
    batch = []
    exports = [{}, {}]
    await run_pair(*tasks[:2], inputs, batch=batch, exports=exports, keep_calls=2, **options)
    cancel = options.get("cancel")
    if cancel is not None and cancel.is_set():
        raise ToolError("Equipo cancelado antes de la segunda etapa.")
    prior = [
        {
            "archivos": list(snapshot)[:10],
            "resumen": str(result.get("summary", ""))[:400],
            "estado": "Ya disponible en esta copia. Solo lectura. No integrado en el original.",
        }
        for result, snapshot in batch
    ]
    shared = {**exports[0], **exports[1]}
    await run_pair(*tasks[2:], {**inputs, "propuestas_sin_aplicar": prior}, batch=batch, inherit=shared, **options)
    paths = set()
    root = options["ctx"].workspace.root.resolve()

    def verify():
        for _, snapshot in batch:
            for path, digest in snapshot.items():
                key = _key(path)
                if key in paths or not isolated_ws.unchanged(root, path, digest):
                    return False
                paths.add(key)
        return True

    if not await asyncio.to_thread(verify):
        raise ToolError("Conflicto entre etapas o con el original. No se integró ningún archivo.")
    return (
        "\n\n".join(f"Propuesta {i}/4\n{sa.as_data(bound(result))}" for i, (result, _) in enumerate(batch, 1))
        + "\n[Cuatro propuestas sin aplicar. Respeta las peticiones de solo resumen.]"
    )
