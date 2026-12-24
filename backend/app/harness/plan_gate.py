"""plan_gate.py — visto bueno antes de un cambio grande (opcional). En «Aceptar ediciones» y «Auto» las ediciones no preguntan: con esto, la primera que
pase de `limit` archivos distintos en la tarea enseña qué se va a hacer y espera. Aprobar vale para el resto de la tarea; rechazar deja lo hecho y
no permite tocar más archivos. Un solo `PlanGate` para el chat principal y todos sus agentes.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

LIMIT = 3
WRITES = ("write_file", "edit_file", "apply_patch", "copy", "move", "delete", "mkdir", "create_document")


def paths_of(name: str, args: dict) -> list[str]:
    if name == "apply_patch":
        text = str(args.get("patch") or args.get("diff") or "")
        found = re.findall(r"(?m)^(?:\+\+\+ (?:b/)?|\*\*\* (?:Add|Update|Delete) File: )(\S+)", text)
        return list(dict.fromkeys([p for p in found if p != "/dev/null"] or ([str(args["path"])] if args.get("path") else [])))
    keys = ("src", "dst") if name == "move" else ("dst",) if name == "copy" else ("path", "file_path")
    return list(dict.fromkeys(str(args[k]) for k in keys if args.get(k)))


@dataclass
class PlanGate:
    limit: int = LIMIT
    state: str = ""                       # "" | approved | rejected
    note: str = ""
    files: list[str] = field(default_factory=list)
    tasks: list[dict] = field(default_factory=list)      # reparto en curso, si lo hay

    def pending(self, name: str, args: dict, norm) -> list[str]:
        """Archivos nuevos que harían pasar del límite; vacío = adelante. Los ya tocados no cuentan otra vez."""
        if self.state == "approved" or name not in WRITES or name == "mkdir":
            return []
        new = [p for p in dict.fromkeys(norm(x) for x in paths_of(name, args)) if p not in self.files]
        return new if len(self.files) + len(new) > self.limit else []

    def touch(self, name: str, args: dict, norm) -> None:
        if name in WRITES and name != "mkdir":
            self.files += [p for p in dict.fromkeys(norm(x) for x in paths_of(name, args)) if p not in self.files]

    def preview(self, new: list[str]) -> str:
        rows = []
        if self.tasks:
            rows += ["Plan:"] + [f"  {i}. {t.get('title') or t.get('agent')}" for i, t in enumerate(self.tasks, 1)] + [""]
        if self.files:
            rows += ["Ya ha cambiado:"] + [f"  {p}" for p in self.files[:20]] + [""]
        return "\n".join([*rows, "Ahora quiere cambiar:", *(f"  {p}" for p in new[:20])])

    def refusal(self) -> str:
        return ("la persona no ha aprobado cambiar más archivos en esta tarea" + (f": {self.note}" if self.note else "") +
                ". No lo intentes con otra herramienta: explica qué has hecho y qué quedaría por cambiar.")
