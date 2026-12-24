"""turn.py — la memoria alrededor de UN turno de conversación, compartida por el chat normal y el modo agente.

  · before_turn: órdenes explícitas sobre la memoria («olvida que…», «borra la memoria») se ejecutan ANTES de responder y devuelven el
    aviso que debe ver el modelo (así lo confirma sin inventar).
  · extract_after_turn: tras responder se extraen datos del mensaje del usuario (patrones, sin modelo) y se guardan en el perfil y en
    el almacén semántico. Una orden sobre la memoria no es información sobre el usuario: no se extrae nada de ella.
Antes esto solo corría en el chat normal: el modo agente no guardaba NADA (ni siquiera «recuerda que…»)."""
from __future__ import annotations

import logging

logger = logging.getLogger("andromeda.memory.turn")


async def before_turn(state, prompt: str, incognito: bool, write: bool = True) -> str | None:
    """Ejecuta una orden de olvidar/borrar si la hay. Devuelve el aviso para el modelo o None. `write=False` (PMN-006): no se ejecuta."""
    if incognito or not write or not (prompt or "").strip():
        return None
    from app.memory.commands import execute_memory_command
    try:
        result = await execute_memory_command(prompt, getattr(state, "memory_profile", None),
                                             getattr(state, "memory_store", None), incognito)
    except Exception as exc:                                    # noqa: BLE001 — la memoria nunca impide responder
        logger.warning(f"Orden de memoria falló: {exc}")
        return None
    return result[1] if result else None


async def extract_after_turn(state, settings, prompt: str, incognito: bool = False, write: bool = True, project_id: str | None = None):
    """Guarda lo que el usuario dijo y merece recordarse. Devuelve el perfil de memoria si la memoria está activa en este turno, o None.
    En incógnito no guarda nada (defensa en profundidad: los llamadores ya lo comprueban). PMN-006: `write=False` (política de memoria
    del turno: solo lectura o sin memoria) tampoco captura nada.
    PMN-005: en un chat de PROYECTO lo capturado se guarda en el ámbito `project:<id>` del almacén y NO en el perfil global ni en lo
    global (antes se filtraba a todos los chats y proyectos); la extracción con modelo en segundo plano (que escribe en global) no se
    ofrece en esos chats (devuelve None)."""
    if incognito or not write:
        return None
    from app.platform_support.flags import get_flag
    from app.memory.commands import is_memory_command
    from app.observability import diagnostics as _dg
    _profile = getattr(state, "memory_profile", None)
    if is_memory_command(prompt or ""):
        return None
    _scope = f"project:{project_id}" if project_id and isinstance(project_id, str) else None
    if _profile is not None and get_flag(settings, "andromeda_mem_autogenerate"):
        try:
            from app.memory.extractor import extract_memories, topic_key
            from app.memory.structure import es_sensible
            nuevos = extract_memories(prompt or "")
            if not get_flag(settings, "andromeda_mem_sensitive"):
                nuevos = [n for n in nuevos if not es_sensible(n[0])]
            for contenido, _categoria, topic in nuevos:
                frase = contenido.strip()
                if frase:
                    frase = frase[0].upper() + frase[1:]
                # Clave acumulable: los gustos, objetivos y notas se suman en vez de reemplazarse.
                if _scope is None:                             # el perfil es global: un chat de proyecto no escribe en él (PMN-005)
                    _profile.upsert_fact(topic_key(topic, frase), frase)
            _store = getattr(state, "memory_store", None)      # también al almacén semántico, para recuperar solo lo relevante
            if _store is not None:
                for contenido, categoria, _topic in nuevos:
                    try:
                        if _scope is None:
                            await _store.save(contenido, source="chat", category=categoria)
                        else:
                            await _store.add_fact(contenido, source="chat", category=categoria, scope=_scope)
                    except Exception as _sexc:                 # noqa: BLE001
                        logger.debug(f"No se pudo indexar el recuerdo: {_sexc}")
            _dg.log("memory", f"extracción: {len(nuevos)} datos guardados",
                    data={"datos": [n[0][:60] for n in nuevos]}, level="success" if nuevos else "info")
        except Exception as _exc:                              # noqa: BLE001
            logger.warning(f"Extracción de memoria falló: {_exc}")
            _dg.log("memory", "fallo en la extracción", detail=str(_exc), level="error")
    return None if _scope is not None else _profile
