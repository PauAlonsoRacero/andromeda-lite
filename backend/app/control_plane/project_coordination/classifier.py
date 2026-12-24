"""core/coordinator/classifier.py — PMN-011: ¿responder aquí, continuar un hilo o proponer una tarea? Determinista (sin modelo).

Conservador: ante la duda NO crea trabajo. Una pregunta corta se contesta en la conversación principal; un mensaje que nombra una
tarea abierta (`#id`) o comparte términos con ella va a ESA tarea; una orden de trabajo (verbo imperativo o texto largo) se PROPONE
como tarea (nada se ejecuta hasta que una persona la acepte). Es heurística: el modelo real puede refinar la propuesta, no ejecutarla.
"""
from __future__ import annotations

import re
import unicodedata

ANSWER, CONTINUE, PROPOSE = "answer_here", "continue_thread", "propose_task"
_VERBS = ("crea", "crear", "haz", "hacer", "implementa", "implementar", "escribe", "escribir", "genera", "generar", "revisa", "revisar",
          "refactoriza", "arregla", "arreglar", "corrige", "corregir", "añade", "añadir", "anade", "analiza", "analizar", "investiga",
          "investigar", "construye", "migra", "migrar", "prepara", "preparar", "redacta", "redactar", "documenta", "optimiza", "envia", "enviar", "envía", "publica", "publicar", "sube", "subir", "elimina", "borra", "send", "publish", "upload", "delete",
          "create", "build", "write", "fix", "implement", "add", "review", "refactor", "generate", "analyze", "analyse", "research",
          "make", "migrate", "prepare", "draft", "document", "optimize", "optimise")
_QUESTION = ("qué", "que", "cómo", "como", "cuál", "cual", "cuándo", "cuando", "dónde", "donde", "quién", "quien", "por qué", "why",
             "what", "how", "which", "when", "where", "who", "is", "are", "can", "does", "do", "puedes", "podrías", "hay")
_STOP = frozenset("de la el los las un una unos unas y o en a al del que se por con para sin sobre es son the and or of to in for on with "
                  "this that tarea task hilo mensaje favor please".split())
OVERLAP_MIN = 0.5
LONG_TEXT = 280


def _fold(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", str(s).lower()) if unicodedata.category(c) != "Mn")


def words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9_]{4,}", _fold(text)) if w not in _STOP}


def classify(text: str, open_tasks: list[dict]) -> dict:
    """`open_tasks`: [{id, title, goal}] abiertas (no terminales). Devuelve {kind, task_id?, reason}."""
    t = str(text or "").strip()
    if not t:
        return {"kind": ANSWER, "task_id": None, "reason": "vacío"}
    ids = {x["id"]: x for x in open_tasks}
    for m in re.findall(r"#([A-Za-z0-9][\w-]{2,})", t):
        if m in ids:
            return {"kind": CONTINUE, "task_id": m, "reason": "nombra la tarea"}
    first = _fold(t).split()[0].strip("¿¡,.:") if t.split() else ""
    imperativo = first in {_fold(v) for v in _VERBS}
    pregunta = t.endswith("?") or t.startswith("¿") or first in {_fold(q) for q in _QUESTION}
    wt = words(t)
    best, score = None, 0.0
    for x in open_tasks:
        wx = words(f"{x.get('title', '')} {x.get('goal', '')}")
        comun = wt & wx
        if len(comun) >= 2 and wt and wx:
            s = len(comun) / min(len(wt), len(wx))
            if s > score:
                best, score = x, s
    if best is not None and score >= OVERLAP_MIN and not imperativo:
        return {"kind": CONTINUE, "task_id": best["id"], "reason": f"comparte términos con la tarea ({score:.2f})"}
    if imperativo or len(t) > LONG_TEXT or t.count("\n") >= 3:
        return {"kind": PROPOSE, "task_id": None, "reason": "orden de trabajo"}
    if pregunta or len(t.split()) <= 12:
        return {"kind": ANSWER, "task_id": None, "reason": "pregunta o mensaje corto"}
    return {"kind": PROPOSE, "task_id": None, "reason": "trabajo no trivial"}
