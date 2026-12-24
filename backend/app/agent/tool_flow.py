"""tool_flow.py — AND-197 (Maestro 12): pasos obligatorios y prerrequisitos entre herramientas, en el harness.

`FlowSpec` declara pasos obligatorios (`required`), prerrequisitos (`prereqs`: B solo tras A) y herramienta terminal. `FlowState`
guarda el estado entre turnos: `check(nombre)` devuelve None (se puede ejecutar) o un mensaje correctivo (NO se ejecuta);
`done(nombre)` se llama tras una ejecución real; `check_finish()` impide terminar con texto antes de la terminal. Sin `FlowSpec`
(`None`) el bucle es libre: `FlowState(None)` permite todo. No usar en tareas abiertas.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class FlowSpec:
    required: tuple[str, ...] = ()
    prereqs: dict[str, tuple[str, ...]] = field(default_factory=dict)
    terminal: str | None = None


class FlowState:
    def __init__(self, spec: FlowSpec | None) -> None:
        self.spec = spec
        self.executed: list[str] = []
        self.finished = False

    def _missing(self, nombre: str) -> list[str]:
        s = self.spec
        need = list(s.prereqs.get(nombre, ()))
        if nombre == s.terminal:
            need += [r for r in s.required if r not in need]
        return [n for n in need if n not in self.executed]

    def check(self, nombre: str) -> str | None:
        if self.spec is None:
            return None
        if self.finished:
            return "El flujo ya terminó: no se admiten más llamadas."
        falta = self._missing(nombre)
        if falta:
            return (f"No se ha ejecutado «{nombre}»: antes hay que completar " + ", ".join(f"«{n}»" for n in falta)
                    + ". Llama a esas herramientas primero.")
        return None

    def done(self, nombre: str) -> None:
        """Registrar SOLO tras ejecutar de verdad."""
        self.executed.append(nombre)
        if self.spec is not None and nombre == self.spec.terminal:
            self.finished = True

    def check_finish(self) -> str | None:
        """Mensaje si el modelo intenta cerrar (texto sin llamadas) antes de la herramienta terminal."""
        s = self.spec
        if s is None or s.terminal is None or self.finished:
            return None
        pend = [n for n in s.required if n not in self.executed]
        return ("No puedes terminar todavía: " + (("faltan " + ", ".join(f"«{n}»" for n in pend) + " y ") if pend else "")
                + f"debes cerrar con «{s.terminal}».")
