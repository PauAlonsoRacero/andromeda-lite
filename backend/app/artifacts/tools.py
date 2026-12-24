"""tools.py — herramientas del agente para artefactos: crear, leer, parchear y exportar (ART-01). El agente trabaja siempre con la
revisión que leyó: un parche sobre una revisión vieja que pisa un cambio del usuario NO se aplica (queda como conflicto)."""
from __future__ import annotations

import contextlib
import hashlib
import json
import re

from app.execution.tools import Tool, ToolContext, ToolError, ToolRegistry, _obj, _str, note_artifact, note_output
from app.artifacts import kinds
from app.artifacts.patch_args import (_draft_hint, draft_fields, prepare_editor_patch as prepare_editor_patch, prepare_patch, requested_numbers as requested_numbers, shape_patch)
from app.artifacts.store import ArtifactError, ArtifactStore, Conflict
from app.platform_support import paths as _paths

MAX_READ = 20000


def store() -> ArtifactStore:
    return ArtifactStore(_paths.data_dir() / "artifacts")


def _guard(ctx: ToolContext) -> ArtifactStore:
    if ctx.extra.get("incognito"):
        raise ToolError("los artefactos se guardan en disco: no están disponibles en incógnito")
    return store()


def _tpl_extra(t: str) -> dict:
    from app.artifacts.templates import EXTRA
    return EXTRA.get(t, {})


def _create(ctx: ToolContext, a: dict) -> str:
    s = _guard(ctx)
    t = str(a.get("type") or "")
    content = a.get("content")
    try:
        k = kinds.get(t)
        if content is None:
            content = k.content_from_args(a)                  # ART2-004: un tipo nuevo construye su contenido sin tocar este archivo
        if content is None and t == "docs" and a.get("markdown"):
            content = k.from_markdown(str(a["markdown"]), str(a.get("title") or ""))
        elif content is None and t == "slides" and a.get("outline"):
            from app.artifacts.kinds.slides import from_outline
            content = from_outline(str(a.get("title") or "Presentación"), a["outline"])
        elif content is None and t == "whiteboard" and a.get("ideas"):
            from app.artifacts.kinds.board import flow_nodes
            nodes, edges = flow_nodes([str(i) for i in a["ideas"][:200]])
            content = {"nodes": nodes, "edges": edges, "groups": []}
        if content is None and a.get("template") and str(a["template"]) in _tpl_extra(t):
            from app.artifacts.templates import content_of            # A5: plantillas declarativas extra (ART2-017)
            content = content_of(t, str(a["template"]))
        art = s.create(t, str(a.get("title") or ""), content, template=a.get("template"), actor="agent")
    except (ArtifactError, ValueError) as exc:
        raise ToolError(str(exc)) from exc
    note_artifact(ctx, art)
    return f"Artefacto creado: id={art['id']} tipo={art['type']} revisión={art['revision']} título={art['title']}"


def requested_slide_count(text: str) -> int | None:
    """Total explícito de una presentación nueva, sin contar instrucciones de edición parcial."""
    match = re.search(
        r"\b(?:haz(?:me)?|crea(?:me)?|prepara(?:me)?|genera(?:me)?|create|make|fes)"
        r"(?: una? (?:presentación|presentació|powerpoint) de)? (\d{1,2}|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez)"
        r" (?:diapositivas|diapositives|slides)\b", text.lower().split("<artifact_context>", 1)[0])
    if not match:
        return None
    token = match.group(1)
    if token.isdecimal():
        return int(token) or None
    return "dos tres cuatro cinco seis siete ocho nueve diez".split().index(token) + 2


def requested_ideas(text: str) -> int | None:
    """Solo una cantidad explícita por diapositiva, nunca un total ambiguo."""
    match = re.search(
        r"\b([1-8]|dos|tres|cuatro|cinco|seis|siete|ocho) (?:ideas|viñetas|puntos)"
        r"(?: explicad[oa]s)? (?:cada una|por diapositiva|en cada diapositiva)\b",
        text.lower().split("<artifact_context>", 1)[0])
    if not match:
        return None
    token = match.group(1)
    return int(token) if token.isdecimal() else "dos tres cuatro cinco seis siete ocho".split().index(token) + 2


def _edit_hint(art: dict) -> str:
    """Ejemplos válidos para el formato abierto, sin incluir contenido de usuario."""
    kind = art["type"]
    if kind == "slides":
        return ('Para una presentación nueva usa un solo artifact_patch con base_revision igual a la revisión leída. '
                'Ejemplo de ops para sustituir las diapositivas de muestra: [{"op":"set","path":"/slides","value":'
                '[{"layout":"title","title":"Tema","subtitle":"Resumen"},'
                '{"layout":"bullets","title":"Puntos clave","bullets":["Idea explicada","Otro dato"],"notes":"Notas"}]}]. '
                'Respeta exactamente el número total solicitado (incluye la portada) y las ideas por diapositiva. No añadas cierre ni preguntas extra. Para editar una diapositiva existente usa '
                '/slides/0/title (índice desde cero) y para añadir usa add en /slides/-. Respeta la selección activa.')
    if kind == "docs":
        return ('Para un documento nuevo usa una sola operación con todos los bloques, por ejemplo '
                'ops=[{"op":"set","path":"/blocks","value":[{"type":"heading","level":1,"text":"Tema"},'
                '{"type":"heading","level":2,"text":"Sección"},{"type":"paragraph","text":"Explicación"}]}]. '
                'No añadas marcas # al texto. Conserva los bloques ajenos si solo se pide un cambio parcial.')
    if kind == "data":
        return ('La tabla se llama data. Mantén source y consulta sus columnas reales. Para añadir un gráfico usa '
                'ops=[{"op":"add","path":"/widgets/-","value":{"id":"graf1","kind":"bar","title":"Resumen",'
                '"sql":"SELECT * FROM data LIMIT 10"}}]. Usa id nuevo y dos columnas (categoría, número). '
                'Si no hay archivo vinculado, pide que se elija un CSV o JSON antes de editar.')
    if kind == "page":
        return ('Para cambiar la página usa ops=[{"op":"set","path":"/html","value":"<style>main{max-width:60rem;margin:auto;padding:2rem}</style><main>…</main>"}]. '
                'Diseña con CSS adaptable, jerarquía, color y espaciado. Usa un fragmento con <style> y <main>, sin doctype, html, head, meta ni body. Conserva los demás campos.')
    if kind == "whiteboard":
        return ('Para añadir un flujo usa ops=[{"op":"flow","items":["Inicio","Revisión","Fin"],"direction":"right"}].')
    if kind == "design":
        for i, board in enumerate(art["content"].get("artboards", [])):
            for j, layer in enumerate(board.get("layers", [])):
                if layer.get("type") == "text":
                    return ('Diseño por capas. Edita el texto con set en '
                            f'/artboards/{i}/layers/{j}/text usando value de tipo string, nunca un objeto. Conserva las capas y source.')
    return ""


def _read(ctx: ToolContext, a: dict) -> str:
    s = _guard(ctx)
    try:
        art = s.get(str(a.get("id") or ""))
    except ArtifactError as exc:
        raise ToolError(str(exc)) from exc
    body = json.dumps(art["content"], ensure_ascii=False)
    cut = len(body) > MAX_READ
    extra = ""
    try:                                                              # ART2-007/010: selección y notas de la persona, como DATOS (no órdenes)
        from app.artifacts import comments as _com, selection as _sel
        extra = "\n".join(x for x in (_sel.selection_context(s, art["id"]), _com.agent_notes_text(s, art["id"])) if x)
    except Exception:                                                 # noqa: BLE001 — leer nunca debe fallar por una nota
        extra = ""
    total = ctx.extra.get("slide_count") if art["type"] == "slides" else None
    ideas = ctx.extra.get("slide_ideas")
    if draft_fields(total, ideas):
        hint = (f"Usa una vez artifact_patch con id y base_revision de esta lectura. Rellena cover y los "
                f"{total - 1} grupos de título y {ideas} ideas de la herramienta. Solo texto, sin ops.")
    else:
        hint = _draft_hint(total, ideas) if total and total <= 12 else _edit_hint(art)
    if total and total > 12:
        hint += f" El array /slides debe contener exactamente {total} objetos, contando la portada."
    extra = "\n".join(filter(None, (hint, extra)))
    if art["type"] == "sheet":
        extra = ('Para cambiar una celda usa ops=[{"op":"cell_set","ref":"B2","value":"texto"}]. '
                 'Incluye una operación por cada celda solicitada en el mismo array. Los números se escriben sin comillas. ref va al mismo nivel que op, sin path ni objetos anidados.\n' + extra)
    return (f"id={art['id']} tipo={art['type']} revisión={art['revision']} título={art['title']}\n{body[:MAX_READ]}{'… (recortado)' if cut else ''}"
            + (f"\n{extra}" if extra else ""))


def _patch(ctx: ToolContext, a: dict) -> str:
    s = _guard(ctx)
    try:
        from app.artifacts import contract as _contract
        from app.artifacts import selection as _sel                  # ART2-009: con una selección activa, el agente solo toca esa región
        aid = str(a.get("id") or "")
        actual = s.get(aid)
        # Se ensaya y, si hace falta, se repara ANTES de la guardia de región: lo que se comprueba es lo que se aplica.
        ops, arreglos = _contract.prepare(actual["type"], actual["content"], a.get("ops"))
        _sel.guard_agent_patch(s, aid, ops or [])
        art = s.patch(aid, int(a.get("base_revision") or 0), ops, actor="agent")
    except Conflict as exc:
        return (f"CONFLICTO: el usuario cambió esas mismas partes en la revisión {exc.current['revision']}; tu parche no se aplicó (queda guardado como "
                f"conflicto {exc.conflict_id} para que lo resuelva). Vuelve a leer el artefacto y propón el cambio sobre lo actual.")
    except (ArtifactError, ValueError) as exc:
        raise ToolError(str(exc)) from exc
    return f"Parche aplicado: revisión {art['revision']}" + (" (formato del parche corregido automáticamente)" if arreglos else "")


def _export(ctx: ToolContext, a: dict) -> str:
    s = _guard(ctx)
    try:
        from app.artifacts import aci
        data, _mime, name = aci.export(s, str(a.get("id") or ""), str(a.get("format") or ""))      # una hoja con fórmulas rotas no se entrega
        rel = str(a.get("path") or name)
        info = ctx.workspace.write_bytes(rel, data)
    except (ArtifactError, ValueError) as exc:
        raise ToolError(str(exc)) from exc
    path = info.get("path", rel) if isinstance(info, dict) else info.path
    note_output(ctx, path, len(data), fmt=name.rsplit(".", 1)[-1].lower(), sha256=hashlib.sha256(data).hexdigest())
    return f"Exportado y verificado (se reabrió): {path} · {len(data)} bytes"


# ── por secciones (ACI): inspeccionar, crear desde un Blueprint, cambiar una sección y comprobar cómo queda ──
def _env(fn):
    """Errores de los motores → mensaje para el modelo; el resultado, JSON compacto delimitado por el propio formato."""
    def run(ctx: ToolContext, a: dict) -> str:
        s = _guard(ctx)
        try:
            return json.dumps(fn(ctx, s, a), ensure_ascii=False, separators=(",", ":"))[:MAX_READ]
        except Conflict as exc:
            raise ToolError(f"la persona cambió esa sección en la revisión {exc.current['revision']}: vuelve a leerla con env_inspect") from exc
        except (ArtifactError, ValueError) as exc:
            raise ToolError(str(exc)) from exc
    return run


def _env_inspect(ctx: ToolContext, s: ArtifactStore, a: dict) -> dict:
    from app.artifacts import aci
    aid = str(a.get("id") or "")
    if a.get("section"):
        art = s.get(aid)
        return {"id": aid, "revision": art["revision"], "section": a["section"], "content": aci.find(art, str(a["section"]))["value"]}
    return aci.inspect(s, aid)


def _env_blueprint(ctx: ToolContext, s: ArtifactStore, a: dict) -> dict:
    from app.artifacts import aci
    from app.environments import blueprint as B
    from app.environments.design_system import BrandStore
    bp = B.parse({k: a[k] for k in ("env_type", "title", "lang", "theme", "brand", "source", "sections") if a.get(k)})
    avisos = [x["message"] for x in B.lint(bp)]
    if a.get("dry_run"):
        return {"blueprint": bp.model_dump(exclude_defaults=True), "warnings": avisos}
    marca = BrandStore(_paths.data_dir()).get(bp.brand) if bp.brand else None
    art = aci.assemble(s, bp, aci.style_for(bp.theme if "theme" in bp.model_fields_set else None, marca), project_id=ctx.extra.get("project_id"))
    note_artifact(ctx, {"title": bp.title, **art})
    return {"id": art["id"], "type": art["type"], "revision": art["revision"], "sections": [x.id for x in bp.sections], "warnings": avisos}


def _env_patch(ctx: ToolContext, s: ArtifactStore, a: dict) -> dict:
    from app.artifacts import aci
    from app.artifacts import selection as _sel
    r = aci.patch_section(s, str(a.get("id") or ""), str(a.get("section") or ""), a.get("content"), base_revision=a.get("base_revision") or None, guard=_sel.guard_agent_patch)
    return {"id": r["id"], "revision": r["revision"], "section": r["section"]}


def _env_check(ctx: ToolContext, s: ArtifactStore, a: dict) -> dict:
    from app.artifacts import visual
    r = visual.check(s, str(a.get("id") or ""), a.get("section") or None)
    secs = [{"id": x["id"], "score": x["score"], "findings": [f"{f['rule']}@{f['where']}: {f['message']}" for f in x["findings"][:8]]} for x in r["sections"] if x["findings"]]
    out = {"revision": r["revision"], "score": r["score"], "ok": r["ok"], "sections": secs[:20]}
    if a.get("compare_to") and r["image"]:
        d = visual.diff(s, str(a["id"]), a.get("section") or None, int(a["compare_to"]))
        out["diff"] = {k: d[k] for k in ("base", "ssim", "changed", "boxes", "new")}
    return out


def register_env_tools(reg: ToolRegistry) -> None:
    from app.environments import blueprint as B
    from app.environments.design_system import THEME_IDS
    ident, sec = _str("Id del artefacto"), _str("Id de la sección (los da env_inspect)")
    reg.register(Tool("env_inspect", "Índice de un artefacto por secciones (diapositiva, apartado, pestaña, lienzo, grupo o gráfico) sin cargarlo entero; con «section», el contenido de esa sección.",
                      _obj({"id": ident, "section": sec}, ["id"]), _env(_env_inspect), read_only=True, category="artifact"))
    reg.register(Tool("env_create_blueprint", "Crea un artefacto con acabado profesional a partir de sus secciones: la composición y el estilo los pone Andromeda. " + B.LAYOUT_DOC.replace("\n", " ")
                      + "No inventes cifras. En «data» cada sección lleva «sql» y el panel «source».",
                      _obj({"env_type": {"type": "string", "enum": list(B.ENVS)}, "title": _str("Título"), "lang": _str("Idioma, dos letras"), "theme": {"type": "string", "enum": list(THEME_IDS)},
                            "brand": _str("Id de una marca guardada"), "source": _str("Solo data: archivo del proyecto"), "sections": {"type": "array", "items": B.SECTION_SCHEMA},
                            "dry_run": {"type": "boolean", "description": "Solo validar el esquema"}}, ["env_type", "title", "sections"]),
                      _env(_env_blueprint), read_only=False, category="artifact"))
    reg.register(Tool("env_patch_section", "Sustituye UNA sección sin tocar las demás. «content»: una sección como en env_create_blueprint (con layout_id) o los campos propios del tipo: slides {title, bullets…}, "
                      "docs {markdown}, sheet {cells:{B2:valor}}, design {layers:{id:{campo:valor}}}, whiteboard {nodes:{id:{campo:valor}}}, data {sql,title,kind}, page {html}.",
                      _obj({"id": ident, "section": sec, "content": {"type": "object"}, "base_revision": {"type": "integer"}}, ["id", "section", "content"]),
                      _env(_env_patch), read_only=False, category="artifact"))
    reg.register(Tool("env_visual_check", "Mide cómo se ve: contraste, textos que se salen o se pisan, exceso de texto, fórmulas rotas y desbordes en móvil. Nota de 0 a 10; por debajo de 8,5 corrige y vuelve a medir (dos veces como mucho). "
                      "«compare_to»: revisión anterior con la que comparar.", _obj({"id": ident, "section": sec, "compare_to": {"type": "integer"}}, ["id"]),
                      _env(_env_check), read_only=True, category="artifact"))


def _register_a5(reg: ToolRegistry) -> None:
    from app.artifacts.check import register_check_tool
    from app.artifacts.templates import register_template_tool
    register_check_tool(reg)
    register_template_tool(reg)


def _template_names(k) -> list[str]:
    names = list(k.templates)
    with contextlib.suppress(Exception):                      # plantillas extra de A5 (ART2-017), si el módulo existe
        names += [n for n in _tpl_extra(k.name) if n not in names]
    return names


def create_description() -> str:
    """ART2-004: generada desde el registro de tipos (nombre, parámetros de creación y plantillas de cada uno)."""
    ks = kinds.all_kinds()
    per = "; ".join(f"{k.name}: {' | '.join(x for x in (kinds.create_doc_of(k), 'plantillas ' + '/'.join(_template_names(k)) if k.templates else '') if x) or 'content'}" for k in ks)
    return f"Crea un artefacto editable de tipo {', '.join(k.name for k in ks)}. {per}. Devuelve su id y revisión."


def patch_description() -> str:
    own = "; ".join(f"{k.name}: {kinds.ops_doc_of(k)}" for k in kinds.all_kinds() if kinds.ops_doc_of(k))
    return ("Cambia un artefacto con operaciones sobre su JSON: {op:set|add|remove, path:'/blocks/2/text', value}. «base_revision» = la revisión que leíste; "
            f"si el usuario cambió lo mismo, el parche no se aplica. En «docs» los bloques tienen id estable: usa block_set/insert/delete/move o rutas "
            f"'/blocks/<id>/campo' en vez de índices (resisten a que la persona edite a la vez). Operaciones y rutas por tipo: {own}.")


def export_description() -> str:
    per = "; ".join(f"{k.name}: " + "/".join(f + (f" ({k.format_notes[f]})" if f in k.format_notes else "") for f in k.formats) for k in kinds.all_kinds())
    return f"Exporta un artefacto a un archivo del proyecto y comprueba que se abre. Formatos por tipo: {per}."


def create_params() -> dict:
    ks = kinds.all_kinds()
    return _obj({"type": {"type": "string", "enum": [k.name for k in ks], "description": "Tipo de artefacto"}, "title": _str("Título"),
                 "template": _str("Plantilla del tipo (ver la lista en la descripción)"),
                 "markdown": _str("Solo docs: contenido en Markdown"), "outline": {"type": "array", "items": {"type": "object"}, "description": "Solo slides"},
                 "ideas": {"type": "array", "items": {"type": "string"}, "description": "Solo whiteboard: textos que se enlazan en un flujo"},
                 "content": {"type": "object", "description": "Contenido completo según el tipo"}}, ["type"])


def export_params() -> dict:
    return _obj({"id": _str("Id"), "format": {"type": "string", "enum": kinds.all_formats(), "description": "Formato (los válidos dependen del tipo)"},
                 "path": _str("Ruta de destino (opcional)")}, ["id", "format"])


def register_artifact_tools(reg: ToolRegistry) -> None:
    register_env_tools(reg)
    _register_a5(reg)                                    # A5: artifact_check y artifact_templates (solo lectura)
    reg.register(Tool("artifact_create", create_description(), create_params(), _create, read_only=False, category="artifact"))
    reg.register(Tool("artifact_read", "Lee un artefacto (tipo, revisión y contenido). Hazlo antes de parchearlo.", _obj({"id": _str("Id")}, ["id"]),
                      _read, read_only=True, category="artifact"))
    reg.register(Tool("artifact_patch", patch_description(),
                      _obj({"id": _str("Id"), "base_revision": {"type": "integer"}, "ops": {"type": "array", "items": {"type": "object"}}}, ["id", "base_revision", "ops"]),
                      _patch, read_only=False, category="artifact", shape=shape_patch, prepare=prepare_patch))
    reg.register(Tool("artifact_export", export_description(), export_params(), _export, read_only=False, category="artifact"))
