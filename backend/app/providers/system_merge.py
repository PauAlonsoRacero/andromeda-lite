"""Una sola capa de sistema, al principio, en cada petición al modelo.

Hay plantillas (Qwen 3.5 de Hugging Face, entre otras) que rechazan un segundo mensaje de sistema o uno que no sea el primero, y Code
y el agente mandan varios: base, memoria, plan, avisos del turno… Aquí se unen justo antes de enviar. Los que van detrás del
historial NO se suben al principio: cambiarían en cada mensaje y obligarían al motor a releer toda la conversación. Se quedan en su
sitio, marcados, dentro del mensaje de usuario de al lado.
"""
from __future__ import annotations

ABRE, CIERRA = "[Instrucciones de Andromeda]", "[/Instrucciones de Andromeda]"


def _texto(m: dict) -> str:
    return str(m.get("content") or "").strip()


def merge_system(messages: list[dict]) -> list[dict]:
    """Mensajes equivalentes con un único `system`, el primero. No modifica los originales."""
    msgs = list(messages or [])
    n = 0
    while n < len(msgs) and msgs[n].get("role") == "system":
        n += 1
    if n <= 1 and not any(m.get("role") == "system" for m in msgs[n:]):
        return msgs
    base = "\n\n".join(t for t in map(_texto, msgs[:n]) if t)
    out: list[dict] = [{**msgs[0], "content": base}] if base else []
    pendientes: list[str] = []

    def bloque() -> str:
        t = f"{ABRE}\n" + "\n\n".join(pendientes) + f"\n{CIERRA}"
        pendientes.clear()
        return t

    for m in msgs[n:]:
        rol = m.get("role")
        if rol == "system":
            if _texto(m):
                pendientes.append(_texto(m))
            continue
        if pendientes and rol == "user" and isinstance(m.get("content") or "", str):
            m = {**m, "content": f"{bloque()}\n\n{m.get('content') or ''}".rstrip()}
        elif pendientes and rol != "tool":            # los resultados de herramientas no se separan de su llamada
            _suelto(out, bloque())
        out.append(m)
    if pendientes:
        _suelto(out, bloque())
    return out


def _suelto(out: list[dict], texto: str) -> None:
    """Sin mensaje de usuario detrás: al final del anterior si es de usuario (dos seguidos también fallan en algunas plantillas)."""
    if out and out[-1].get("role") == "user" and isinstance(out[-1].get("content") or "", str):
        out[-1] = {**out[-1], "content": f"{out[-1].get('content') or ''}\n\n{texto}".lstrip()}
    else:
        out.append({"role": "user", "content": texto})
