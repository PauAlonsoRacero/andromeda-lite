"""capabilities.py — ART2-022: perfil de capacidades por TIPO de artefacto (mínima agencia sobre la infraestructura de Code).

Un documento no hereda terminal, red ni credenciales: el perfil dice qué herramientas VE el agente mientras trabaja en un artefacto de ese
tipo (lista blanca: lo que no está no existe para el modelo), qué puede hacer con archivos, y que no hay red ni ejecución. Se aplica con
`restrict(...)` sobre el `only_tools` que ya usa el bucle del agente (misma mecánica que los perfiles de tarea `resumir/informe/refactor`
de `agent/permissions.py`: solo se INTERSECA, nunca se amplía). Ampliar un perfil exige una aprobación EXACTA de la persona: un nombre de
herramienta literal en `grants` (sin comodines); ningún texto —instrucción, skill, estilo, comentario, mensaje— concede nada.
El tipo sale SIEMPRE del almacén (`profile_for_artifact`), nunca de lo que diga el cliente o el modelo."""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

_NAME = re.compile(r"^[a-z][a-z0-9_]{1,40}$")

BASE = frozenset({"artifact_read", "artifact_check", "artifact_templates", "env_inspect", "env_visual_check"})       # solo lectura del propio artefacto
EDIT = frozenset({"artifact_patch", "env_patch_section"})                                              # editar el artefacto (no escribe archivos del proyecto)
EXPORT = frozenset({"artifact_export"})                                           # escribe UN archivo exportado en el proyecto
CONTEXT = frozenset({"read_file", "list_dir", "find_files", "search_files"})      # leer archivos del proyecto como contexto
QUERY = frozenset({"query_data"})                                                 # SQL de solo lectura sobre un archivo de datos


@dataclass(frozen=True)
class Profile:
    kind: str
    tools: frozenset
    files: str                    # "none" | "read" | "export"  (export = escribe solo el archivo exportado)
    network: bool = False
    exec: bool = False
    model: str = "local"          # declarativo: el contenido del artefacto no sale a proveedores externos

    def describe(self) -> dict:
        return {"kind": self.kind, "tools": sorted(self.tools), "files": self.files, "network": self.network, "exec": self.exec, "model": self.model}


PROFILES: dict[str, Profile] = {
    "docs": Profile("docs", BASE | EDIT | EXPORT | CONTEXT, "export"),
    "slides": Profile("slides", BASE | EDIT | EXPORT | CONTEXT, "export"),
    "sheet": Profile("sheet", BASE | EDIT | EXPORT | CONTEXT | QUERY, "export"),
    "design": Profile("design", BASE | EDIT | EXPORT, "export"),
    "whiteboard": Profile("whiteboard", BASE | EDIT | EXPORT, "export"),
    "page": Profile("page", BASE | EDIT | EXPORT, "export"),
    # panel de datos: SOLO LEE (archivos y SQL SELECT); edita su propia especificación, pero no exporta ni escribe archivos del proyecto
    "data": Profile("data", BASE | EDIT | CONTEXT | QUERY, "read"),
}
DEFAULT = Profile("*", BASE | EDIT, "none")           # tipo sin perfil propio: lo mínimo


class GrantError(ValueError):
    pass


def profile_for(kind: str) -> Profile:
    return PROFILES.get(str(kind), DEFAULT)


def valid_grants(grants: Iterable[str] | None) -> set[str]:
    """Aprobaciones exactas: nombres literales de herramienta. Comodines, listas disfrazadas o texto libre se RECHAZAN (no se «arreglan»)."""
    out: set[str] = set()
    for g in grants or ():
        if not isinstance(g, str) or not _NAME.match(g):
            raise GrantError(f"aprobación no válida «{str(g)[:40]}»: debe ser el nombre exacto de una herramienta")
        out.add(g)
    return out


def tool_set(kind: str, available: Iterable[str], grants: Iterable[str] | None = None) -> set[str]:
    """Herramientas que VE el agente: (perfil ∪ aprobaciones exactas) ∩ las que existen."""
    return (set(profile_for(kind).tools) | valid_grants(grants)) & set(available)


def restrict(only: set[str] | None, kind: str, available: Iterable[str], grants: Iterable[str] | None = None) -> set[str]:
    """Intersecta un `only_tools` previo (perfil de tarea, persona…) con el del tipo: pedir más no concede más."""
    base = tool_set(kind, available, grants)
    return base if only is None else base & set(only)


def check(kind: str, tool: str, grants: Iterable[str] | None = None) -> tuple[bool, str]:
    if tool in profile_for(kind).tools or tool in valid_grants(grants):
        return True, ""
    return False, f"«{tool}» no está en el perfil de capacidades de un artefacto «{kind}»"


def profile_for_artifact(store, aid: str) -> Profile:
    """El tipo se lee del almacén (fuente de verdad), nunca de la petición."""
    return profile_for(store.get(aid)["type"])
