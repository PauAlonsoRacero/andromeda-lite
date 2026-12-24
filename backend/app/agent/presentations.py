"""presentations.py — `create_presentation`: crea un .pptx real (con notas del orador) desde un texto markdown sencillo (1.4)."""
from __future__ import annotations

from app.execution.tools import Tool, ToolContext, ToolError, ToolRegistry, _obj, _str, note_output


def available() -> bool:
    import importlib.util
    try:                                    # R5: sondear sin importar (importar pptx cuesta ~100 ms y decenas de MB)
        return importlib.util.find_spec("pptx") is not None
    except (ImportError, ValueError):
        return False


def _handler(ctx: ToolContext, a: dict) -> str:
    from app.docspec.builder import parse_slides
    from app.core.workspace import WorkspaceError
    path = str(a.get("path", ""))
    if not path.lower().endswith(".pptx"):
        raise ToolError("la ruta debe terminar en .pptx")
    contenido = str(a.get("content", ""))
    if not parse_slides(contenido):
        raise ToolError("el contenido está vacío: empieza con «# Título» y añade diapositivas con «## Título»")
    try:
        info = ctx.workspace.write_document(path, contenido)       # versión previa + escritura atómica
    except (WorkspaceError, ValueError) as exc:
        raise ToolError(str(exc)) from exc
    note_output(ctx, info.path, info.size)
    n = len(parse_slides(contenido))
    return f"Creada la presentación {info.path} ({n} diapositiva(s), {info.size} bytes)"


DESCRIPTION = ("Crea una presentación .pptx con notas del orador. El contenido es markdown sencillo: «# Título» = portada (la línea siguiente es el subtítulo), "
               "«## Título» = diapositiva nueva, «- punto» = viñetas (dos espacios más = subpunto), una tabla markdown = tabla, y «Notas: …» = notas del orador. "
               "Ejemplo: {\"path\": \"charla.pptx\", \"content\": \"# Mi charla\\nSubtítulo\\n\\n## Puntos clave\\n- uno\\n- dos\\nNotas: decir esto en voz alta\"}. "
               "Máximo 60 diapositivas y 12 viñetas por diapositiva; escribe frases cortas.")


def register_presentation_tools(reg: ToolRegistry) -> None:
    if not available():
        return
    reg.register(Tool("create_presentation", DESCRIPTION,
                      _obj({"path": _str("Ruta del .pptx dentro del proyecto"), "content": _str("Contenido en markdown sencillo")},
                           ["path", "content"]), _handler, read_only=False, category="files"))
