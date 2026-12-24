"""aside.py — pregunta lateral (side chat) mientras el agente trabaja (1.4).

Una sola llamada al modelo, SIN herramientas, que ve un resumen acotado de la tarea y de la actividad del agente.
No modifica la tarea, no escribe en el historial y no pasa por el bucle del agente: es de solo lectura por construcción.
Del trabajo solo se muestran NOMBRES de herramientas, éxito/fallo y el texto del propio agente; nunca los resultados
de herramientas (pueden venir de la web o de archivos ajenos: no se reinyectan como contexto de otra llamada).
"""
from __future__ import annotations

MAX_QUESTION = 2000
MAX_ASIDES_PER_JOB = 20
MAX_TASK_CHARS = 1500
MAX_EVENTS = 25
MAX_ASSISTANT_CHARS = 400
MAX_ANSWER_CHARS = 4000

SYSTEM = (
    "Eres el asistente lateral de Andromeda. Otro agente está ejecutando una tarea y NO debes interrumpirlo. "
    "Responde de forma breve y directa a la pregunta del usuario usando solo lo que se te cuenta abajo y tu conocimiento general. "
    "No puedes ejecutar nada ni cambiar la tarea en curso: si el usuario quiere cambiarla, dile que cancele y reformule. "
    "Si no sabes algo del estado de la tarea, dilo en vez de suponerlo."
)


def describe_activity(events: list[dict]) -> str:
    """Resumen acotado y sin resultados de herramientas."""
    lineas: list[str] = []
    for ev in events:
        t = ev.get("type")
        if t == "tool":
            lineas.append(f"- herramienta {str(ev.get('name'))[:60]}: {'ok' if ev.get('ok') else 'falló'}")
        elif t == "assistant" and ev.get("text"):
            lineas.append(f"- el agente dijo: {str(ev['text'])[:MAX_ASSISTANT_CHARS]}")
        elif t == "approval":
            lineas.append(f"- pidió permiso para {str(ev.get('name'))[:60]}")
        elif t == "stopped":
            lineas.append(f"- se detuvo: {str(ev.get('reason'))[:80]}")
        elif t == "compacted":
            lineas.append("- se compactó el contexto")
    return "\n".join(lineas[-MAX_EVENTS:]) or "- (aún sin actividad)"


def build_messages(task: str, status: str, events: list[dict], question: str) -> list[dict]:
    ctx = (f"Tarea del agente (lo que pidió el usuario):\n{task[:MAX_TASK_CHARS]}\n\n"
           f"Estado: {status}\nActividad reciente:\n{describe_activity(events)}")
    return [{"role": "system", "content": SYSTEM},
            {"role": "system", "content": ctx},
            {"role": "user", "content": question}]
