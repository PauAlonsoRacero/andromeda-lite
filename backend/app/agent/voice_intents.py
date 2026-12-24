"""agent/voice_intents.py — NEW-21: hablar con Andromeda MIENTRAS una tarea trabaja, sin cancelarla por accidente.

Amplía lo que ya existe (no es otro agente): el dictado local (`/api/voice/transcribe`), los trabajos (`agent/jobs.JobManager`, con
su cancelación), la redirección en puntos seguros (P76, `core/runs/mailbox`) y la pregunta lateral (`/api/agent/jobs/{id}/aside`).

Intenciones SEPARADAS, deterministas (sin modelo) y en los seis idiomas de la interfaz:
  stop_speech   «para», «calla», «stop»…   → solo se corta la lectura en voz alta; el trabajo sigue (nunca cancela).
  cancel_task   hace falta nombrar la tarea: «cancela la tarea», «cancel the task»… → cancelación del trabajo correcto.
  redirect_task «cambia…», «en vez de…», «instead…» → `change_goal` en el buzón P76: se aplica en el siguiente punto seguro e
                invalida las aprobaciones pendientes (si cambian argumentos sensibles, se vuelve a pedir permiso).
  progress      «¿cómo vas?», «status»… → resumen del estado sin llamar al modelo.
  aside         otra pregunta (termina en «?») con una tarea en marcha → la pregunta lateral de solo lectura existente.
  new_task / unclear   sin tarea en marcha es una tarea nueva; con tarea en marcha y sin intención clara no se aplica nada.
Correlación: el mensaje va al run indicado; sin run y con dos tareas activas → ambiguo (se pregunta, no se adivina).
Privacidad: no se registra el texto dictado, solo la intención; el audio temporal ya lo borra `media/voice.transcribe_bytes`.
"""
from __future__ import annotations

import re
import unicodedata

INTENTS = ("stop_speech", "cancel_task", "redirect_task", "progress", "aside", "new_task", "unclear")
MAX_PER_RUN = 30
MAX_TEXT = 2000

_TASK = r"(tarea|trabajo|task|job|tache|aufgabe|tasca|feina|任务)"
_CANCEL = r"(cancela\w*|anula\w*|aborta\w*|deten\w*|para\b|cancel\w*|abort\w*|stop\b|annule\w*|arrete\w*|abbrechen|stopp\w*|cancel·la\w*|atura\w*)"
_STOP = (r"^(para|parar|calla|callate|silencio|basta|stop|quiet|shut up|hush|tais[- ]toi|arrete|chut|stopp|ruhe|halt|prou|calla't|"
         r"atura|停|别说了|安静)( ya| please| por favor| s'il te plait| bitte)?[.!]*$")
_PROGRESS = (r"(como vas|como va|que tal va|progreso|en que estas|que estas haciendo|estado de la tarea|how is it going|how's it going|"
             r"progress|status|what are you doing|ou en es|ou en est|avancement|fortschritt|wie weit|stand der|com va|com vas|进度|怎么样了)")
_REDIRECT = (r"^(cambia|cambialo|en vez de|en lugar de|mejor|no,|usa|utiliza|corrige|change|instead|actually|use|rather|switch to|"
             r"plutot|utilise|remplace|stattdessen|nimm|verwende|andere|canvia|en comptes de|millor|fes servir|改成|换成|不要)")


def _norm(text: str) -> str:
    t = unicodedata.normalize("NFKD", str(text or "").strip().lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", t.replace("¿", "").replace("¡", ""))


def classify(text: str, *, active: bool) -> dict:
    """{intent, text}: `text` es lo que se aplicaría (la corrección, la pregunta), ya acotado."""
    raw = str(text or "").strip()[:MAX_TEXT]
    n = _norm(raw)
    if not n:
        return {"intent": "unclear", "text": ""}
    if re.search(_CANCEL, n) and re.search(_TASK, n) or re.search(r"(取消|停止)任务", n):
        return {"intent": "cancel_task", "text": ""}
    if re.match(_STOP, n):
        return {"intent": "stop_speech", "text": ""}
    if re.search(_PROGRESS, n):
        return {"intent": "progress", "text": ""}
    if re.match(_REDIRECT, n):
        return {"intent": "redirect_task" if active else "new_task", "text": raw}
    if not active:
        return {"intent": "new_task", "text": raw}
    if raw.endswith(("?", "？")):
        return {"intent": "aside", "text": raw}
    return {"intent": "unclear", "text": raw}


def progress_summary(job) -> dict:
    """Estado de un trabajo SIN modelo: lo que de verdad consta en sus eventos."""
    evs = list(getattr(job, "events", []) or [])
    tools = [e for e in evs if e.get("type") == "tool"]
    last = tools[-1] if tools else None
    return {"run_id": job.id, "status": job.status, "tools_done": len(tools), "tools_failed": sum(1 for e in tools if e.get("ok") is False),
            "last_tool": (last or {}).get("name"), "pending_approvals": len(getattr(job, "pending", {}) or {}),
            "task": str((getattr(job, "meta", {}) or {}).get("task", ""))[:160]}
