"""tools.py — herramientas del agente para artefactos: crear, leer, parchear y exportar (ART-01). El agente trabaja siempre con la
revisión que leyó: un parche sobre una revisión vieja que pisa un cambio del usuario NO se aplica (queda como conflicto)."""
from __future__ import annotations

import contextlib
import hashlib
import json
import re

from app.execution.tools import Tool, ToolContext, ToolError, ToolRegistry, _obj, _str, note_artifact, note_output
from app.artifacts import kinds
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


def _unique_patch_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Claves duplicadas en la operación")
    return result


def _repair_widget_add(raw: str) -> list:
    """Nemotron invierte los dos cierres finales de una única alta de gráfico."""
    if not raw.endswith("}]}"):
        raise ValueError("Cierre inesperado")
    ops = json.loads(raw[:-2] + "}]", object_pairs_hook=_unique_patch_keys)
    if not isinstance(ops, list) or len(ops) != 1 or not isinstance(ops[0], dict):
        raise ValueError("Se esperaba una operación")
    op = ops[0]
    if (set(op) != {"op", "path", "value"} or op["op"] != "add"
            or op["path"] != "/widgets/-" or not isinstance(op["value"], dict)):
        raise ValueError("Operación de gráfico no reconocida")
    return ops


def _echoed_draft(ops: list, count: int) -> bool:
    """Nemotron a veces repite literalmente las diapositivas fuera de value."""
    if len(ops) != count + 1 or not isinstance(ops[0], dict):
        return False
    patch = ops[0]
    slides = patch.get("value")
    return (patch.get("op") == "set" and patch.get("path") == "/slides"
            and isinstance(slides, list) and slides[:count] == ops[1:]
            and all(isinstance(s, dict) and "layout" in s and "op" not in s and "path" not in s
                    for s in ops[1:]))


def _redundant_cover(ops: list, count: int) -> bool:
    """Una portada suelta tras un borrador completo no es una segunda operación."""
    if len(ops) != 2:
        return False
    patch, extra = ops
    slides = patch.get("value")
    return (
        patch.get("op") == "set" and patch.get("path") == "/slides"
        and isinstance(slides, list) and len(slides) == count
        and all(isinstance(slide, dict) and slide.get("title") for slide in slides)
        and slides[0].get("layout") == "title"
        and extra.get("layout") == "title" and isinstance(extra.get("title"), str)
        and set(extra) <= {"layout", "title", "subtitle"}
    )


def _draft_with_trailing_slide(raw: str, count: int) -> list | None:
    """Lee la lista completa y comprueba el objeto suelto sin tocar el texto de las diapositivas."""
    prefix = re.match(r'\[\s*\{\s*"op"\s*:\s*"set"\s*,\s*"path"\s*:\s*"/slides"\s*,\s*"value"\s*:\s*', raw)
    if not prefix:
        return None
    decoder = json.JSONDecoder(object_pairs_hook=_unique_patch_keys)
    try:
        slides, end = decoder.raw_decode(raw, prefix.end())
        tail = raw[end:].strip()
        if not tail.startswith(","):
            return None
        tail = tail[1:].lstrip()
        extra, end = decoder.raw_decode(tail)
    except json.JSONDecodeError:
        return None
    if not isinstance(extra, dict) or tail[end:].strip() not in ("]}", "]"):
        return None
    patch = {"op": "set", "path": "/slides", "value": slides}
    if _redundant_cover([patch, extra], count):
        return [patch]
    # En borradores con total explícito solo se conservan las primeras N páginas.
    # Nunca descartar una operación adicional ni aceptar un documento parcial.
    if (isinstance(slides, list) and len(slides) >= count
            and all(isinstance(s, dict) and s.get("title") for s in slides)
            and slides[0].get("layout") == "title"
            and set(extra) <= {"id", "layout", "title", "bullets"}
            and extra.get("layout") == "bullets" and isinstance(extra.get("title"), str)
            and isinstance(extra.get("bullets"), list)
            and all(isinstance(point, str) for point in extra["bullets"])):
        return [patch]
    return None


def _nested_draft_revision(raw: str, args: dict) -> dict:
    """Solo borradores vírgenes. No inferir la revisión ni sustituir una distinta."""
    patch = json.loads(raw[1:], object_pairs_hook=_unique_patch_keys)
    if (not isinstance(patch, dict) or set(patch) != {"op", "path", "value", "base_revision"}
            or patch["op"] != "set" or patch["path"] != "/slides"
            or not isinstance(patch["value"], list)):
        raise ValueError("Operación de borrador no válida")
    revision = patch.pop("base_revision")
    outer = args.get("base_revision", revision)
    if type(revision) is not int or type(outer) is not int or revision != 1 or revision != outer:
        raise ValueError("Revisiones incompatibles")
    return dict(args, ops=[patch], base_revision=revision)


def draft_fields(count, ideas):
    """Contrato plano solo para un borrador breve con cantidades explícitas."""
    if not count or not ideas or not 2 <= count <= 12 or (count - 1) * (ideas + 1) > 40:
        return {}
    fields = {"cover": _str("Título de portada")}
    for i in range(1, count):
        fields[f"title_{i}"] = _str(f"Título de contenido {i}")
        for j in range(1, ideas + 1):
            fields[f"idea_{i}_{j}"] = _str(f"Idea {j} de la diapositiva de contenido {i}")
    return fields


def draft_schemas(schemas, extra):
    """Solo cambia la representación de una herramienta ya autorizada."""
    fields = draft_fields(extra.get("slide_count"), extra.get("slide_ideas"))
    if not fields or extra.get("artifact_kind") != "slides" or not extra.get("artifact_scope"):
        return schemas
    props = {"id": _str("Id del artefacto leído"), "base_revision": {"type": "integer"}, **fields}
    result = []
    for schema in schemas:
        fn = schema.get("function", {})
        if fn.get("name") == "artifact_patch":
            fn = dict(fn, parameters=dict(_obj(props, list(props)), additionalProperties=False),
                      description="Completa la presentación una vez. Rellena los campos de texto sin listas ni ops.")
            schema = dict(schema, function=fn)
        result.append(schema)
    return result


def _flat_draft(args, count, ideas):
    fields = draft_fields(count, ideas)
    # Algunos modelos cuentan la portada como otra diapositiva de contenido.
    # Admitir solo un grupo sobrante completo, nunca claves arbitrarias.
    required = {"id", "base_revision", *fields}
    surplus = {f"title_{count}", *(f"idea_{count}_{j}" for j in range(1, ideas + 1))}
    if set(args) == required | surplus and all(isinstance(args[key], str) for key in surplus):
        args = {key: args[key] for key in required}
    if (not fields or set(args) != required
            or type(args["base_revision"]) is not int or args["base_revision"] != 1
            or not all(isinstance(args[key], str) and args[key].strip() for key in fields)):
        return args, "Completa todos los títulos e ideas y usa el id y la revisión inicial leídos."
    slides = [{"layout": "title", "title": args["cover"]}]
    for i in range(1, count):
        slides.append({"layout": "bullets", "title": args[f"title_{i}"],
                       "bullets": [args[f"idea_{i}_{j}"] for j in range(1, ideas + 1)]})
    return {"id": args["id"], "base_revision": args["base_revision"],
            "ops": [{"op": "set", "path": "/slides", "value": slides}]}, ""


def _draft_hint(total: int, ideas: int | None = None) -> str:
    slides = [{"layout": "title", "title": "Tema"}] + [
        {"layout": "bullets", "title": f"Sección {i}", "bullets": [f"Idea {j+1}" for j in range(ideas or 2)]}
        for i in range(1, total)]
    ops = [{"op": "set", "path": "/slides", "value": slides}]
    requirement = f"Cada diapositiva de contenido tendrá exactamente {ideas} ideas. " if ideas else ""
    return (requirement + f"Usa un único artifact_patch con la revisión leída como base_revision y exactamente "
            f"{total} diapositivas incluida la portada. Sustituye los textos y adapta las ideas a la petición. "
            "No repitas la portada ni añadas más operaciones. Envía ops como lista JSON, sin comillas: "
            + json.dumps(ops, ensure_ascii=False, separators=(",", ":")))


def requested_numbers(text: str) -> dict[str, str]:
    """Convierte solo literales numéricos pedidos explícitamente para una celda."""
    matches = re.findall(
        r"\b(?:número|number|zahl)\s+(-?(?:0|[1-9][0-9]{0,13})(?:\.[0-9]{1,8})?)"
        r"\s+(?:en|in|a|dans|到)\s+([a-z]{1,3}[1-9][0-9]{0,5})\b",
        text.split("<artifact_context>", 1)[0], re.I)
    return {ref.upper(): value for value, ref in matches if len(value.replace(".", "")) <= 15}


def _typed_cell(op: dict, numbers: dict) -> dict:
    ref, value = op.get("ref"), op.get("value")
    if (op.get("op") == "cell_set" and isinstance(ref, str) and isinstance(value, str)
            and numbers.get(ref.upper()) == value):
        return dict(op, value=float(value) if "." in value else int(value))
    return op


def _whole_json(raw: str) -> list | None:
    """La lista de operaciones si el texto es JSON completo con adornos (``` o comas finales). None si está cortado o es otra cosa."""
    from app.artifacts import contract
    try:
        ops = contract.parse_text(raw)
    except (ValueError, RecursionError):
        return None
    return ops if isinstance(ops, list) else None


def prepare_editor_patch(args: dict, count: int | None = None, *, kind: str = "",
                         ideas: int | None = None, numbers: dict | None = None) -> tuple[dict, str]:
    """Valida antes de mostrar la aprobación. Solo limita un borrador nuevo, nunca una edición parcial."""
    if kind == "slides" and count and ideas and "ops" not in args:
        return _flat_draft(args, count, ideas)
    ops = args.get("ops")
    try:
        if isinstance(ops, str):
            raw = ops.strip()
            try:
                if kind == "page":
                    # Algunos modelos envían el HTML multilínea sin escapar los saltos.
                    # Conservar el contenido exacto sin aceptar JSON truncado ni otras rutas.
                    try:
                        ops = json.loads(raw, object_pairs_hook=_unique_patch_keys)
                    except json.JSONDecodeError:
                        if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", raw):
                            raise
                        ops = json.loads(raw, strict=False, object_pairs_hook=_unique_patch_keys)
                        if not (isinstance(ops, list) and len(ops) == 1 and isinstance(ops[0], dict)
                                and set(ops[0]) == {"op", "path", "value"} and ops[0]["op"] == "set"
                                and ops[0]["path"] == "/html" and isinstance(ops[0]["value"], str)):
                            raise
                else:
                    ops = json.loads(raw)
            except json.JSONDecodeError:
                entero = None if kind == "page" else _whole_json(raw)      # completo, pero entre ``` o con una coma de más
                if entero is not None:
                    return prepare_editor_patch({**args, "ops": entero}, count, kind=kind, ideas=ideas, numbers=numbers)
                if kind == "slides" and '"base_revision"' in raw:
                    if count and raw.startswith("["):
                        try:
                            draft = _nested_draft_revision(raw, args)
                        except ValueError:
                            pass
                        else:
                            return prepare_editor_patch(draft, count, kind=kind, ideas=ideas)
                    return args, (
                        "Has incluido base_revision dentro de ops. Lee el artefacto con artifact_read y usa "
                        "la revisión actual como parámetro independiente. Cierra la última diapositiva, "
                        "la lista de diapositivas, la operación y la lista de operaciones en ese orden: }]}]. "
                        'Ejemplo de estructura: {"base_revision":1,"ops":[{"op":"set","path":"/slides",'
                        '"value":[{"layout":"title","title":"Título"}]}]}. Sustituye la revisión y el contenido.'
                    )
                # Solo los cierres observados en Nemotron. No se inventan claves,
                # texto ni valores. El objeto validado pasa por política y aprobación.
                if kind == "data":
                    ops = _repair_widget_add(raw)
                else:
                    path = {"docs": "/blocks", "slides": "/slides"}.get(kind)
                    if not path:
                        raise
                    repaired = _draft_with_trailing_slide(raw, count) if kind == "slides" and count else None
                    if repaired:
                        ops = repaired
                    elif kind == "slides" and count and raw.endswith("]}]}]"):
                        decoded, end = json.JSONDecoder(object_pairs_hook=_unique_patch_keys).raw_decode(raw)
                        if raw[end:] != "}]" or not isinstance(decoded, list) or not _echoed_draft(decoded, count):
                            raise
                        ops = decoded[:1]
                    elif kind == "slides" and count and raw.endswith('"]}]}'):
                        # Texto final completo, pero falta cerrar la última diapositiva.
                        try:
                            ops = json.loads(raw[:-4] + "}]}]", object_pairs_hook=_unique_patch_keys)
                        except json.JSONDecodeError:
                            # Si el último campo era una lista, solo faltaba el corchete exterior.
                            ops = [json.loads(raw[1:], object_pairs_hook=_unique_patch_keys)]
                    elif raw.startswith("[") and raw.endswith("]}") and not raw.endswith("]]}"):
                        # Falta exclusivamente el corchete de la lista exterior.
                        ops = [json.loads(raw[1:])]
                    elif kind == "slides" and raw.endswith("}]]"):
                        # El modelo cerró ambas listas sin cerrar la operación.
                        ops = json.loads(raw[:-1] + "}]", object_pairs_hook=_unique_patch_keys)
                    elif raw.endswith("]]}]"):
                        ops = json.loads(raw[:-3] + "}]}]")
                    elif raw.endswith("]]}"):
                        ops = json.loads(raw[:-2] + "}]")
                    else:
                        raise
                    if not (isinstance(ops, list) and len(ops) == 1 and isinstance(ops[0], dict)
                            and ops[0].get("op") == "set" and ops[0].get("path") == path
                            and isinstance(ops[0].get("value"), list)):
                        raise
        if not isinstance(ops, list) or not ops or any(not isinstance(op, dict) for op in ops):
            return args, "Usa ops como lista no vacía de objetos con op, no como texto."
        if kind == "slides" and count and (_redundant_cover(ops, count) or _echoed_draft(ops, count)):
            ops = ops[:1]
        if count and len(ops) == 1 and ops[0].get("op") == "set" and ops[0].get("path") == "/slides":
            slides = ops[0].get("value")
            if isinstance(slides, str):
                slides = json.loads(slides)
            if not isinstance(slides, list) or len(slides) < count:
                return args, f"El usuario pidió {count} diapositivas en total, incluida la portada. Completa el array /slides."
            draft = slides[:count]
            if kind == "slides" and ideas:
                for i, slide in enumerate(draft):
                    if not isinstance(slide, dict) or slide.get("layout") != "bullets":
                        continue
                    points = slide.get("bullets")
                    if isinstance(points, list) and len(points) > ideas:
                        draft[i] = dict(slide, bullets=points[:ideas])
            ops = [dict(ops[0], value=draft)]
    except (ValueError, RecursionError):
        return args, "ops debe ser un array JSON real de objetos, sin comillas envolventes. Reenvía la lista completa y válida."
    if kind == "sheet" and numbers:
        ops = [_typed_cell(op, numbers) for op in ops]
    return dict(args, ops=ops), ""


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
                      _patch, read_only=False, category="artifact"))
    reg.register(Tool("artifact_export", export_description(), export_params(), _export, read_only=False, category="artifact"))
