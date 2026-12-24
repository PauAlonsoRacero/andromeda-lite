"""patch_args.py — prepara los argumentos de `artifact_patch` antes de pedir permiso: arregla cierres conocidos, completa el borrador plano
y rechaza lo ambiguo. Sin disco ni red."""
from __future__ import annotations

import json
import re

from app.execution.tool_schema import _obj, _str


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


def shape_patch(schema: dict, extra: dict) -> dict:
    """Solo cambia la representación de una herramienta ya autorizada."""
    fields = draft_fields(extra.get("slide_count"), extra.get("slide_ideas"))
    if not fields or extra.get("artifact_kind") != "slides" or not extra.get("artifact_scope"):
        return schema
    props = {"id": _str("Id del artefacto leído"), "base_revision": {"type": "integer"}, **fields}
    fn = dict(schema["function"], parameters=dict(_obj(props, list(props)), additionalProperties=False),
              description="Completa la presentación una vez. Rellena los campos de texto sin listas ni ops.")
    return dict(schema, function=fn)


def prepare_patch(args: dict, extra: dict) -> tuple[dict, str]:
    """Con un entorno abierto, repara o rechaza el parche antes de pedir permiso."""
    if not extra.get("artifact_scope"):
        return args, ""
    return prepare_editor_patch(args, extra.get("slide_count"), kind=extra.get("artifact_kind", ""),
                                ideas=extra.get("slide_ideas"), numbers=extra.get("sheet_numbers"))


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
