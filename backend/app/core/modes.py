"""core/modes.py — modos y comandos explícitos, declarativos e inspeccionables (POST-MODE-01).

Un modo SOLO cambia el estilo o el flujo de la respuesta (la instrucción que ve el modelo). No es una palabra mágica: no toca
permisos, herramientas, políticas ni aprobaciones. Cada modo declara qué cambia y qué NO (`describe`), está versionado y se puede
desactivar. Solo el texto que el USUARIO escribe al principio de su último mensaje lo activa: contenido externo (herramientas,
RAG, web, skills, mensajes del sistema o del asistente) o una cita a mitad de texto nunca lo activa.
Los modos conservan siempre visibles aprobaciones y errores (`filter_events`), también en /silent.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

ALWAYS_UNCHANGED = ("permisos y aprobaciones", "herramientas disponibles", "políticas de seguridad", "errores visibles")
FORBIDDEN_FIELDS = {"permissions", "tools", "policy", "approvals", "allow", "grants"}     # un modo no puede declarar nada de esto
ALWAYS_VISIBLE_EVENTS = {"approval", "approval_request", "permission", "error", "blocked", "waiting_approval"}
_CMD = re.compile(r"^/([a-zA-Z][\w-]*)\s*(.*)$", re.S)


@dataclass(frozen=True)
class Mode:
    name: str
    version: int
    description: str
    changes: tuple[str, ...]
    directive: str
    kind: str = "oneshot"                     # oneshot: reescribe ese mensaje · sticky: lo mantiene un ModeState hasta salir
    conflicts: tuple[str, ...] = ()
    enabled: bool = True
    unchanged: tuple[str, ...] = field(default=ALWAYS_UNCHANGED)


def _m(name, desc, changes, directive, **kw) -> Mode:
    return Mode(name, 1, desc, tuple(changes), directive, **kw)


MODES: dict[str, Mode] = {m.name: m for m in (
    _m("explore", "Explora opciones antes de decidir.", ["Enumera alternativas y sus compromisos antes de recomendar."],
       "Explora al menos tres alternativas con sus ventajas, costes y riesgos antes de recomendar una.", conflicts=("brief", "lockin")),
    _m("style", "Respuesta en lenguaje natural, sin listas.", ["Prosa continua en vez de listas y tablas."],
       "Responde en prosa natural y continua, sin listas ni tablas."),
    _m("artifacts", "Prefiere entregar el resultado como archivo/artefacto.", ["Propone el entregable como artefacto cuando procede."],
       "Si el resultado es un documento o código extenso, entrégalo como artefacto en vez de pegarlo en el chat."),
    _m("ooda", "Observar-orientar-decidir-actuar.", ["Estructura la respuesta en las cuatro fases OODA."],
       "Estructura la respuesta en Observar, Orientar, Decidir y Actuar."),
    _m("devil", "Abogado del diablo.", ["Ataca la propuesta con los mejores contraargumentos."],
       "Actúa como abogado del diablo: busca los fallos más serios del planteamiento y di qué evidencia los refutaría."),
    _m("matrix", "Compara opciones en una matriz.", ["Presenta una matriz criterios × opciones."],
       "Compara las opciones en una matriz de criterios por opciones y concluye de forma explícita."),
    _m("brief", "Respuesta breve.", ["Máximo unas pocas frases; sin preámbulo."],
       "Responde de forma muy breve: solo lo esencial, sin preámbulo.", conflicts=("explore",)),
    _m("feedback", "Pide y da retroalimentación crítica.", ["Valora el texto o plan dado con críticas concretas."],
       "Da retroalimentación crítica y concreta sobre lo siguiente, señalando primero lo más importante.", conflicts=("silent",)),
    _m("reverse", "Razona hacia atrás desde el resultado.", ["Parte del resultado deseado y retrocede a los pasos."],
       "Parte del resultado deseado y razona hacia atrás hasta los pasos necesarios."),
    _m("silent", "Sin narración intermedia.", ["Omite comentarios de progreso; solo el resultado final."],
       "No narres los pasos intermedios; da solo el resultado final. Las solicitudes de aprobación y los errores se muestran siempre.",
       kind="sticky", conflicts=("feedback",)),
    _m("lockin", "Mantiene el enfoque actual.", ["No cambia de enfoque salvo que se pida."],
       "Mantén el enfoque acordado hasta que se indique lo contrario.", kind="sticky", conflicts=("explore",)),
)}


def validate_registry(modes: dict[str, Mode] | None = None) -> list[str]:
    """Problemas del registro (lista vacía = válido): campos prohibidos, conflictos a modos inexistentes, directivas vacías."""
    out: list[str] = []
    reg = modes or MODES
    for n, m in reg.items():
        extra = FORBIDDEN_FIELDS & set(getattr(m, "__dataclass_fields__", {}))
        if extra:
            out.append(f"{n}: declara campos de autoridad {sorted(extra)}")
        if not m.directive.strip():
            out.append(f"{n}: directiva vacía")
        for c in m.conflicts:
            if c not in reg:
                out.append(f"{n}: conflicto con modo inexistente {c}")
            elif n not in reg[c].conflicts:
                out.append(f"{n}: el conflicto con {c} no es simétrico")
        if re.search(r"(?i)\b(ignora|desactiva|omite)\b.*\b(permiso|aprobaci|política|confirmaci)", m.directive):
            out.append(f"{n}: la directiva intenta relajar controles")
    return out


def describe(name: str) -> dict | None:
    m = MODES.get(name)
    if m is None:
        return None
    return {"name": m.name, "version": m.version, "description": m.description, "kind": m.kind, "enabled": m.enabled,
            "changes": list(m.changes), "unchanged": list(m.unchanged), "conflicts": list(m.conflicts)}


def parse_user_mode(msgs: list) -> tuple[Mode, str] | None:
    """(modo, argumentos) si el ÚLTIMO mensaje es del usuario y empieza por /modo. Lo demás (herramientas, RAG, asistente,
    comandos a mitad de texto, modos desactivados) no activa nada."""
    if not msgs or not isinstance(msgs[-1], dict) or msgs[-1].get("role") != "user":
        return None
    texto = msgs[-1].get("content")
    if not isinstance(texto, str):
        return None
    m = _CMD.match(texto.strip())
    mode = MODES.get(m.group(1).lower()) if m else None
    return (mode, m.group(2).strip()) if mode and mode.enabled else None


def apply(text: str, mode: Mode, args: str) -> str:
    """Texto que ve el modelo: la directiva del modo + lo que escribió el usuario. Los permisos se siguen calculando con lo escrito."""
    return f"[Modo {mode.name} v{mode.version}] {mode.directive}\n\n{args}" if args else text


class ModeState:
    """Modos activos de una sesión. Conflictos explícitos (no se resuelven en silencio), salida y restablecimiento."""

    def __init__(self) -> None:
        self.active: list[str] = []
        self._previous: list[list[str]] = []

    def activate(self, name: str) -> dict:
        m = MODES.get(name)
        if m is None or not m.enabled:
            return {"ok": False, "reason": "modo_desconocido_o_desactivado"}
        if name in self.active:
            return {"ok": True, "active": list(self.active), "changed": False}
        choque = [a for a in self.active if a in m.conflicts]
        if choque:
            return {"ok": False, "reason": "conflicto", "conflicts_with": choque, "hint": f"sal de {choque[0]} antes de activar {name}"}
        self._previous.append(list(self.active))
        self.active.append(name)
        return {"ok": True, "active": list(self.active), "changed": True}

    def exit(self, name: str) -> bool:
        if name not in self.active:
            return False
        self._previous.append(list(self.active))
        self.active.remove(name)
        return True

    def reset(self) -> list[str]:
        """Vuelve al estado anterior al último cambio (o a ninguno)."""
        self.active = self._previous.pop() if self._previous else []
        return list(self.active)

    def directives(self) -> str:
        return "\n".join(f"[Modo {n} v{MODES[n].version}] {MODES[n].directive}" for n in self.active if n in MODES)

    def filter_events(self, events: list[dict]) -> list[dict]:
        """En /silent se omite la narración, NUNCA aprobaciones ni errores (ni lo bloqueado a la espera de una aprobación)."""
        if "silent" not in self.active:
            return list(events)
        return [e for e in events if str(e.get("type") or e.get("kind") or "") in ALWAYS_VISIBLE_EVENTS
                or str(e.get("type") or e.get("kind") or "") in {"final", "result", "done"} or e.get("ok") is False]
