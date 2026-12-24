"""core/actions_schema.py — acciones de archivo como JSON validado (P13).

Camino principal: el modelo devuelve `{"acciones":[…]}` (por herramientas nativas o por `format` con este esquema) y cada
acción se valida con Pydantic (`extra="forbid"`, rutas relativas, límites de longitud, nombres reservados de Windows,
separadores normalizados) ANTES de llegar al pipeline de permisos (core/permissions, vía file_actions._gate). Si la
validación falla, `parse()` devuelve el error exacto para devolvérselo al modelo y permitir UN reintento. El parser de
bloques ```andromeda:*``` (regex) sigue como respaldo.
"""
from __future__ import annotations

import json
import re

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

MAX_PATH = 400
MAX_BODY = 200_000
_WIN_RESERVED = re.compile(r"^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?$", re.I)


def _ruta(v: str) -> str:
    raw = str(v).replace("\\", "/")
    if not raw.strip():
        raise ValueError("ruta vacía")
    if len(raw) > MAX_PATH:
        raise ValueError(f"ruta demasiado larga (> {MAX_PATH})")
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw) or raw.startswith("~") or raw.startswith("//"):
        raise ValueError("solo rutas RELATIVAS al proyecto (sin '/', 'C:' ni '~' al inicio)")
    partes = [p for p in raw.split("/") if p not in ("", ".")]
    if not partes:
        raise ValueError("ruta vacía o raíz")
    for seg in partes:
        if seg == "..":
            raise ValueError("'..' no permitido")
        if _WIN_RESERVED.match(seg):
            raise ValueError(f"nombre reservado de Windows: {seg}")
        if seg != seg.rstrip(" .") or ":" in seg or any(ord(c) < 32 for c in seg):
            raise ValueError(f"nombre no válido: {seg!r}")
    return "/".join(partes)


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=MAX_PATH)

    @field_validator("path")
    @classmethod
    def _p(cls, v):
        return _ruta(v)


class WriteFile(_Base):
    tool: str = Field(pattern="^write_file$")
    content: str = Field(max_length=MAX_BODY)


class EditFile(_Base):
    tool: str = Field(pattern="^edit_file$")
    find: str = Field(min_length=1, max_length=MAX_BODY)
    replace: str = Field(max_length=MAX_BODY)


class ReadFile(_Base):
    tool: str = Field(pattern="^read_file$")


class ListDir(_Base):
    tool: str = Field(pattern="^list_dir$")


class DeleteFile(_Base):
    tool: str = Field(pattern="^delete_file$")


class MoveFile(_Base):
    tool: str = Field(pattern="^move_file$")
    to: str = Field(min_length=1, max_length=MAX_PATH)

    @field_validator("to")
    @classmethod
    def _t(cls, v):
        return _ruta(v)


TOOLS = {"write_file": WriteFile, "edit_file": EditFile, "read_file": ReadFile, "list_dir": ListDir,
         "delete_file": DeleteFile, "move_file": MoveFile}
MAX_ACTIONS = 20


def tool_definitions() -> list[dict]:
    """Para la API de herramientas nativas de Ollama."""
    out = []
    for name, m in TOOLS.items():
        sch = m.model_json_schema()
        sch.pop("title", None)
        sch["properties"].pop("tool", None)
        sch["required"] = [r for r in sch.get("required", []) if r != "tool"]
        out.append({"type": "function", "function": {"name": name, "description": f"Acción de archivo {name} (ruta relativa al proyecto)",
                                                     "parameters": sch}})
    return out


def format_schema() -> dict:
    """Para `format` de Ollama cuando el modelo no soporta herramientas nativas."""
    return {"type": "object", "additionalProperties": False, "required": ["acciones"],
            "properties": {"acciones": {"type": "array", "maxItems": MAX_ACTIONS,
                                        "items": {"anyOf": [m.model_json_schema() for m in TOOLS.values()]}}}}


def validate_action(d: dict):
    """Instancia validada o lanza ValueError con el error EXACTO (para devolverlo al modelo)."""
    if not isinstance(d, dict):
        raise ValueError("cada acción debe ser un objeto")
    m = TOOLS.get(d.get("tool"))
    if m is None:
        raise ValueError(f"tool desconocida: {d.get('tool')!r}; usa una de {sorted(TOOLS)}")
    try:
        return m.model_validate(d)
    except ValidationError as exc:
        raise ValueError("; ".join(f"{'.'.join(str(x) for x in e['loc']) or 'acción'}: {e['msg']}" for e in exc.errors()[:5])) from None


def parse(raw: str) -> tuple[list, str | None]:
    """(acciones validadas, error). Con error, la lista va vacía: no se ejecuta nada a medias."""
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw or "").strip())
    try:
        d = json.loads(t)
    except ValueError as exc:
        return [], f"JSON no válido: {exc}"
    acc = d.get("acciones") if isinstance(d, dict) else None
    if not isinstance(acc, list):
        return [], 'falta la lista "acciones"'
    if len(acc) > MAX_ACTIONS:
        return [], f"demasiadas acciones (> {MAX_ACTIONS})"
    out = []
    for i, a in enumerate(acc):
        try:
            out.append(validate_action(a))
        except ValueError as exc:
            return [], f"acción {i}: {exc}"
    return out, None


_INTENT = re.compile(r"\b(crea|crear|escribe|escribir|guarda|guardar|genera|generar|modifica|modificar|edita|editar|borra|borrar|"
                     r"elimina|renombra|mueve|create|write|save|edit|delete|rename|move)\b.{0,60}\b(archivo|fichero|carpeta|"
                     r"documento|file|folder|\.\w{1,5})\b", re.I | re.S)


def wants_file_change(text: str) -> bool:
    return bool(_INTENT.search(text or ""))


def to_file_actions(acts: list) -> list:
    """Convierte acciones validadas al FileAction del parser clásico (mismo pipeline de permisos y Workspace)."""
    from app.execution.file_actions import FileAction
    mapa = {"write_file": "write", "edit_file": "edit", "read_file": "read", "list_dir": "read", "delete_file": "delete",
            "move_file": "move"}
    out = []
    for a in acts:
        attrs = {"path": a.path}
        body = ""
        if isinstance(a, WriteFile):
            body = a.content
        elif isinstance(a, EditFile):
            attrs["find"], attrs["replace"] = a.find, a.replace
        elif isinstance(a, MoveFile):
            attrs = {"src": a.path, "dst": a.to}
        out.append(FileAction(action=mapa[a.tool], attrs=attrs, body=body))
    return out


def retry_prompt(error: str) -> str:
    """Mensaje para el ÚNICO reintento: el error exacto y el esquema; nada más."""
    return (f"Tu lista de acciones no es válida: {error}. Devuelve SOLO JSON con el esquema {{\"acciones\":[…]}} "
            "(rutas relativas al proyecto, sin '..'). Tienes una vez más; si vuelve a fallar no se hará nada.")
