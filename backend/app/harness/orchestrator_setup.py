"""harness/orchestrator_setup.py — prepara el reparto entre agentes de una tarea de Andromeda Code a partir de la petición."""
from __future__ import annotations

from app.harness.orchestrator import MAX_TASKS, Orchestrator
from app.observability import prompt_versions as prompts

CLOUD_PARALLEL = 3


def parallel_for(body: dict, model: str) -> int:
    """Agentes de solo lectura a la vez. En local, uno: comparten el modelo cargado y alternar contextos vacía su caché."""
    value = body.get("agents_parallel")
    if isinstance(value, int) and not isinstance(value, bool):
        return max(1, min(value, MAX_TASKS))
    from app.agent.model_handoff import is_cloud
    return CLOUD_PARALLEL if is_cloud(model) else 1


def trusted(profiles: dict) -> frozenset:
    """Agentes integrados que se lanzan sin preguntar. Lo que hagan dentro sigue pidiendo permiso; los importados sí preguntan."""
    return frozenset(n for n, s in profiles.items() if s.source == "builtin" and not s.writes and not n.startswith("skill-"))


def main_layer() -> dict:
    return {"role": "system", "content": prompts.text("orquestador.principal")}


def build(*, profiles: dict, layers: list[dict], only_main: list[str], instructions: str, body: dict, model: str, intent, resumed: bool,
          roles: dict | None = None, slot_of=None, pages=None) -> Orchestrator:
    """`roles`: {papel: (chat, modelo, modo, num_ctx)} de los papeles con modelo propio; `slot_of(spec)` dice qué papel es cada agente."""
    skip = set(only_main)
    writer = [c for c in layers if c["content"] not in skip]
    reader = [c for c in layers if (instructions and c["content"] == instructions) or c["content"].startswith("MAPA DEL PROYECTO")]
    return Orchestrator(profiles=profiles, writer_layers=writer, reader_layers=reader, parallel=parallel_for(body, (roles or {}).get("explore", (None, model))[1]),
                        review=body.get("agents_review", True) is not False, intent=intent, enabled=not resumed,
                        chat_for=(lambda spec: roles.get(slot_of(spec))) if roles else None, pages=pages)
