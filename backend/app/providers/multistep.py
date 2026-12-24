"""multistep.py — detectar problemas de VARIOS PASOS o VARIAS CONDICIONES y darles el andamiaje que necesitan (15-dic-2026).

Problema medido: un enunciado como «3 cajas, la primera el doble que la segunda, la tercera 5 menos… si en total hay 45» puntuaba
0,11 en `linear_orchestrator._complexity_score` → potencia «low» → el modelo más pequeño y SIN razonamiento. Lo mismo con
horarios con restricciones o cálculos financieros encadenados. Las señales de antes miraban la naturaleza léxica («demuestra»,
«refactoriza», código) pero no cuántos datos y condiciones hay que combinar.

Señales (deterministas, explicables; umbrales HIPÓTESIS a calibrar con la batería «multistep» del diagnóstico avanzado):
  · datos: 3+ cifras distintas en el enunciado
  · condiciones/restricciones: «si», «excepto», «no puede», «como máximo», «al menos»… (es, en, ca)
  · relaciones entre cantidades: «el doble», «la mitad», «más que», «%», «cada»…
  · secuencia: «primero», «luego», «después», «finalmente», «además»…
  · enumeración: 3+ líneas de lista
`signals(prompt)` → 0..10. Con ≥ THRESHOLD el orquestador sube la potencia y el prompt lleva `razonamiento.varios_pasos`.
"""
from __future__ import annotations

import re

THRESHOLD = 3
_NUM = re.compile(r"(?<![\w])\d+(?:[.,]\d+)*")
_ENUM = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+", re.M)
_COND = (" si ", "excepto", "salvo", "a menos que", "siempre que", "solo puede", "sólo puede", "no puede", "no pueden",
         "como máximo", "como mucho", "al menos", "como mínimo", "sin que", "con la condición", "debe ", "deben ",
         " if ", "unless", "except", "at least", "at most", "cannot", "can't", "must ", " només ", "no pot", "com a màxim",
         "com a mínim", "excepte")
_REL = ("el doble", "la mitad", "el triple", "más que", "menos que", "por ciento", "%", "proporción", " cada ", "por cada",
        "twice", "half", "more than", "less than", " per ", " each ", "el doble", "la meitat", "més que", "menys que")
_SEQ = ("primero", "luego", "después", "a continuación", "finalmente", "por último", "además", "y entonces",
        "first", "then", "after that", "finally", "afterwards", "primer ", "després", "finalment", "a més")


def signals(prompt: str) -> int:
    """Cuántos factores de «varios pasos/condiciones» tiene el enunciado (0..10)."""
    if not prompt:
        return 0
    p = " " + re.sub(r"\s+", " ", prompt.lower()) + " "
    n = 0
    if len(set(_NUM.findall(prompt))) >= 3:
        n += 1
    n += min(sum(1 for c in _COND if c in p), 3)
    n += min(sum(1 for r in _REL if r in p), 2)
    n += min(sum(1 for s in _SEQ if s in p), 3)
    if len(_ENUM.findall(prompt)) >= 3:
        n += 1
    return n


def is_multistep(prompt: str) -> bool:
    return signals(prompt) >= THRESHOLD


DEFAULT_HINT = ("Esta petición tiene varios datos, condiciones o pasos encadenados. Antes de responder: anota los datos y TODAS las "
                "condiciones, resuelve paso a paso usando el resultado exacto de cada paso, comprueba que el resultado cumple cada "
                "condición y termina con la respuesta final clara. Si falta un dato, dilo en vez de suponerlo.")


def hint(prompt: str) -> str:
    """Instrucción versionada (backend/prompts/razonamiento.varios_pasos.md) si el enunciado es de varios pasos; si no, ''."""
    if not is_multistep(prompt):
        return ""
    from app.observability.prompt_versions import text
    return text("razonamiento.varios_pasos", DEFAULT_HINT)


DEFAULT_AGENT_HINT = ("Antes de la primera acción, usa update_plan para escribir los pasos de la tarea y márcalos al terminarlos. "
                      "Al final, repasa el plan: si algún paso o condición quedó sin cumplir, termínalo o dilo claramente.")


def agent_hint(prompt: str, *, has_plan_tool: bool = True) -> str:
    """Para el agente: el andamiaje de siempre + plan explícito (si la herramienta update_plan está disponible)."""
    h = hint(prompt)
    if not h or not has_plan_tool:
        return h
    from app.observability.prompt_versions import text
    return h + "\n" + text("razonamiento.varios_pasos_agente", DEFAULT_AGENT_HINT)


DEFAULT_VERIFY = ("Revisa la respuesta anterior: vuelve a leer el enunciado, rehaz cada cálculo con sus datos y comprueba todas las condiciones. "
                  "Si hay un error, corrígelo. Termina siempre con la respuesta final en el formato pedido.")


def verify_messages(messages: list[dict], answer: str) -> list[dict]:
    """La conversación + la primera respuesta + la orden de revisión (prompt versionado razonamiento.verificar_varios_pasos)."""
    from app.observability.prompt_versions import text
    return [*messages, {"role": "assistant", "content": answer or ""},
            {"role": "user", "content": text("razonamiento.verificar_varios_pasos", DEFAULT_VERIFY)}]
