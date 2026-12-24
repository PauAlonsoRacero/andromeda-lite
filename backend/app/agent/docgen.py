"""docgen.py — `create_document`: documentos desde un guion DECLARATIVO (Fase 3, principio D1).

El modelo no escribe binarios: emite un guion JSON, `docspec` lo valida (mensajes accionables), renderiza de forma determinista
y `verify` reabre el resultado. Si hay defectos duros el archivo NO se conserva (queda la última versión buena) y el modelo recibe el
motivo; tras 2 fallos seguidos en la misma ruta se le dice que pare y se lo cuente al usuario.
"""
from __future__ import annotations

import hashlib

from app.execution.tools import Tool, ToolContext, ToolError, ToolRegistry, _obj, _str, note_output
from app.docspec.render import render
from app.docspec.schema import SpecError, validate
from app.docspec.verify import verify

OUTPUT_DIR = "outputs"
MAX_FIX_ITERATIONS = 2


def available() -> bool:
    return True


def _target(path: str, fmt: str) -> str:
    path = str(path or "").strip().replace("\\", "/")
    if not path:
        raise ToolError("indica «path», p. ej. informe.docx")
    if not path.lower().endswith("." + fmt):
        raise ToolError(f"la ruta debe terminar en .{fmt} (el formato del guion es «{fmt}»)")
    return path if "/" in path else f"{OUTPUT_DIR}/{path}"      # contrato de salidas: lo generado vive en outputs/


def _handler(ctx: ToolContext, a: dict) -> str:
    from app.core.workspace import WorkspaceError
    spec_in = a.get("spec")
    fails: dict = ctx.extra.setdefault("docgen_fails", {})
    key = str(a.get("path", ""))
    try:
        spec = validate(spec_in)
    except SpecError as exc:
        fails[key] = fails.get(key, 0) + 1
        raise ToolError(_fix_msg("El guion no es válido", exc.problems, fails[key])) from None
    rel = _target(a.get("path"), spec["format"])
    try:
        data = render(spec, ctx.workspace.read_image_bytes)
    except (ValueError, WorkspaceError) as exc:
        fails[key] = fails.get(key, 0) + 1
        raise ToolError(_fix_msg("No pude generar el archivo", [str(exc)], fails[key])) from None
    rep = verify(data, spec, libreoffice=bool(ctx.extra.get("docgen_libreoffice")))
    if not rep.ok:
        fails[key] = fails.get(key, 0) + 1
        raise ToolError(_fix_msg("El archivo generado tiene defectos y NO se guardó (se conserva la versión anterior)", rep.fallos, fails[key]))
    fails.pop(key, None)
    _guard_external_edit(ctx, rel, bool(a.get("replace_external")))
    try:
        info = ctx.workspace.write_bytes(rel, data)
    except (WorkspaceError, ValueError) as exc:
        raise ToolError(str(exc)) from exc
    sha = hashlib.sha256(data).hexdigest()
    note_output(ctx, info.path, info.size, fmt=spec["format"], sha256=sha)
    return f"Creado {info.path} ({info.size} bytes, {spec['format']}).\n{rep.footer()}"


def _guard_external_edit(ctx: ToolContext, rel: str, replace_external: bool) -> None:
    """Si alguien editó el archivo fuera de Andromeda (su hash no es el de la última versión que escribimos), NO se pisa sin preguntar.
    La versión previa queda guardada de todos modos, pero el usuario decide: el modelo debe preguntarle y repetir con replace_external=true."""
    from app.core.workspace import _resolve_inside
    p = _resolve_inside(ctx.workspace.root, rel)
    if not p.is_file() or replace_external:
        return
    vs = ctx.workspace.versions or None
    last = None
    if vs:
        h = [r for r in vs.history(rel) if r["after"]]
        last = h[0]["after"] if h else None
    if last is None or hashlib.sha256(p.read_bytes()).hexdigest() != last:
        raise ToolError(f"«{rel}» ya existe y no es la última versión generada aquí (alguien lo editó o es un archivo tuyo). "
                        "No lo sobrescribo sin preguntar: pregunta al usuario; si confirma, repite con replace_external=true "
                        "(la versión actual se guarda y se puede restaurar), o elige otro nombre.")


def _fix_msg(head: str, problems: list[str], n: int) -> str:
    body = head + ":\n- " + "\n- ".join(problems[:10])
    if n >= MAX_FIX_ITERATIONS:
        return body + ("\nYa lo intentaste dos veces: PARA, no reintentes. Cuéntale al usuario qué falló y qué tendría que cambiar.")
    return body + "\nCorrige el guion y vuelve a llamar a create_document."


DESCRIPTION = (
    "Crea archivos de oficina desde un guion JSON: documento o informe (Word .docx, PDF, md, html), presentación o diapositivas "
    "(PowerPoint .pptx) y hoja de cálculo o tabla de gastos/presupuesto (Excel .xlsx). Úsala SIEMPRE que pidan uno de esos "
    "archivos; tú NO escribes el archivo, se genera solo. "
    "spec = {\"version\":1,\"format\":…,\"title\":…} más: para docx/pdf/md/html «blocks» (heading{level 1-3,text}, paragraph{text}, "
    "list{ordered,items:[texto|{text,items}]}, table{header,rows,align}, image{path,caption}, note{text}, pagebreak); "
    "para xlsx «sheets» [{name,columns:[{name,type: text|number|integer|percent|date|boolean}],rows,formulas:[{cell,formula}]}] "
    "(los números pueden ir como 1234.5 o «1.234,50»; fórmulas con nombre en inglés como =SUM(B2:B4), AVERAGE, IF, SUMIF, "
    "ROUND… sobre hojas del mismo libro; una fila de total puede llevar la fórmula en su celda); "
    "para pptx «slides» [{title,subtitle,bullets,table,notes}] (máx. 60). "
    "Ejemplo: {\"path\":\"informe.docx\",\"spec\":{\"version\":1,\"format\":\"docx\",\"title\":\"Informe\",\"blocks\":"
    "[{\"type\":\"heading\",\"level\":1,\"text\":\"Resumen\"},{\"type\":\"paragraph\",\"text\":\"Texto.\"}]}}. "
    "Se guarda en outputs/ salvo que des una carpeta. Si el guion es inválido, el error dice qué corregir.")


def register_docgen_tools(reg: ToolRegistry) -> None:
    reg.register(Tool("create_document", DESCRIPTION,
                      _obj({"path": _str("Ruta del archivo (extensión = formato)"),
                            "spec": {"type": "object", "description": "Guion declarativo versión 1"},
                            "replace_external": {"type": "boolean", "description": "Solo tras confirmarlo el usuario: sobrescribe un archivo editado fuera de Andromeda"}},
                           ["path", "spec"]),
                      _handler, read_only=False, category="files"))
