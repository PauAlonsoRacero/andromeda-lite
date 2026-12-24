"""prefix_layers.py — colocación de capas de sistema DINÁMICAS para conservar el prefijo de la caché KV.

Evidencia (pruebas reales 08/12/2026, `kv_prefix`, M4 Max · gemma4:12b): la caché del prefijo FUNCIONA (turno 2: TTFT 15,3 s → 0,26 s),
pero en el turno 3 la guía «craft» (`core/craft.guidance_for_conv`, web/documento/código según lo que se pide) aparece por primera vez
como una capa de sistema justo tras la base, ANTES del historial: todo lo que viene detrás se reevalúa (en una conversación larga son
miles de tokens). `ANDROMEDA_FREEZE_CRAFT=1` ya evita que la guía CAMBIE después, pero no que su primera aparición rompa el prefijo.

`ANDROMEDA_CRAFT_TAIL=1` (apagado por defecto: cambia dónde ve el modelo la guía) la coloca justo ANTES del último mensaje de usuario:
el historial anterior queda idéntico turno a turno. Reversión: quitar la variable. Es una pieza pura: no toca red ni disco.
"""
from __future__ import annotations

import os


def tail_enabled() -> bool:
    return os.environ.get("ANDROMEDA_CRAFT_TAIL", "").strip().lower() in ("1", "true", "yes", "on")


def place_guidance(capas: list[dict], mensajes: list[dict], guia: str) -> tuple[list[dict], list[dict]]:
    """Devuelve (capas, mensajes). Apagado (por defecto): la guía se añade al final de `capas`, como hasta ahora. Encendido: va como
    mensaje de sistema inmediatamente antes del ÚLTIMO mensaje de usuario (si no hay ninguno, queda en `capas`). Nunca se intercala
    entre una llamada del asistente y su resultado, porque el último mensaje de usuario precede a toda la ronda de herramientas."""
    if not guia or not str(guia).strip():
        return capas, mensajes
    capa = {"role": "system", "content": guia}
    if not tail_enabled():
        return [*capas, capa], mensajes
    idx = next((i for i in range(len(mensajes) - 1, -1, -1) if mensajes[i].get("role") == "user"), None)
    if idx is None:
        return [*capas, capa], mensajes
    return capas, [*mensajes[:idx], capa, *mensajes[idx:]]


def turn_tail_enabled() -> bool:
    return os.environ.get("ANDROMEDA_TURN_TAIL", "").strip().lower() not in ("0", "false", "no", "off")


def place_turn_layers(capas: list[dict], mensajes: list[dict], del_turno: list[dict]) -> tuple[list[dict], list[dict]]:
    """E14: las capas que dependen de ESTE mensaje (tipo de tarea, guía, trabajo previo…) van justo antes de él cuando ya hay
    conversación. Delante del historial, cada mensaje nuevo obligaba a releerla entera. En el primer mensaje no se mueve nada."""
    if not del_turno or not turn_tail_enabled():
        return capas, mensajes
    idx = next((i for i in range(len(mensajes) - 1, -1, -1) if mensajes[i].get("role") == "user"), None)
    if not idx or not any(m.get("role") == "assistant" for m in mensajes[:idx]):
        return capas, mensajes
    ids = {id(c) for c in del_turno}
    mover = [c for c in capas if id(c) in ids]
    while idx > 0 and mensajes[idx - 1].get("role") == "system":     # delante de lo que ya se colocó para este turno (skill activa, avisos)
        idx -= 1
    return [c for c in capas if id(c) not in ids], [*mensajes[:idx], *mover, *mensajes[idx:]]
