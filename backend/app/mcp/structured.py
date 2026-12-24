"""AND-104 — validación de `structuredContent` contra el `outputSchema` de una herramienta MCP (spec 2025-06-18, «Tools»).

La spec dice: si hay `outputSchema`, el servidor DEBE devolver `structuredContent` conforme y el cliente DEBERÍA validarlo
(«validate tool results before passing to LLM»). No hay `jsonschema` en las dependencias, así que aquí va un validador mínimo y
acotado del subconjunto que importa: type, enum, const, properties, required, additionalProperties, items, allOf/anyOf/oneOf/not,
$ref local (`#/…`), límites numéricos, de longitud y de tamaño. NO evalúa `pattern` (la expresión la elige el servidor: riesgo
de ReDoS) ni `format`; las palabras clave desconocidas se ignoran. Es un filtro de contrato, no un validador completo.
"""
from __future__ import annotations

_MAX_DEPTH = 24
_MAX_ERRORS = 12


def _tipo_ok(valor, t: str) -> bool:
    if t == "object":
        return isinstance(valor, dict)
    if t == "array":
        return isinstance(valor, list)
    if t == "string":
        return isinstance(valor, str)
    if t == "boolean":
        return isinstance(valor, bool)
    if t == "null":
        return valor is None
    if t == "integer":
        return (isinstance(valor, int) and not isinstance(valor, bool)) or (isinstance(valor, float) and valor.is_integer())
    if t == "number":
        return isinstance(valor, (int, float)) and not isinstance(valor, bool)
    return True                                            # tipo desconocido: no se afirma nada


def _resolver(ref: str, raiz):
    if not isinstance(ref, str) or not ref.startswith("#"):
        return None                                        # solo referencias locales: nunca se sale a buscar nada
    nodo = raiz
    for parte in [p for p in ref[1:].split("/") if p]:
        parte = parte.replace("~1", "/").replace("~0", "~")
        if isinstance(nodo, dict) and parte in nodo:
            nodo = nodo[parte]
        elif isinstance(nodo, list) and parte.isdigit() and int(parte) < len(nodo):
            nodo = nodo[int(parte)]
        else:
            return None
    return nodo


def _iguales(a, b) -> bool:
    if isinstance(a, bool) != isinstance(b, bool):
        return False                                       # True no es 1 en JSON
    return a == b


def _val(inst, esq, raiz, ruta: str, prof: int, err: list[str]) -> None:
    if len(err) >= _MAX_ERRORS:
        return
    if esq is True or esq is None:
        return
    if esq is False:
        err.append(f"{ruta}: no se admite ningún valor")
        return
    if not isinstance(esq, dict):
        return
    if prof > _MAX_DEPTH:
        err.append(f"{ruta}: esquema demasiado profundo")
        return
    if "$ref" in esq:
        destino = _resolver(esq["$ref"], raiz)
        if destino is None:
            err.append(f"{ruta}: referencia no resoluble")
            return
        _val(inst, destino, raiz, ruta, prof + 1, err)
    t = esq.get("type")
    if t is not None:
        tipos = t if isinstance(t, list) else [t]
        if not any(_tipo_ok(inst, x) for x in tipos if isinstance(x, str)):
            err.append(f"{ruta}: debía ser {'|'.join(str(x) for x in tipos)}")
            return
    if isinstance(esq.get("enum"), list) and not any(_iguales(inst, v) for v in esq["enum"]):
        err.append(f"{ruta}: valor fuera de los permitidos")
    if "const" in esq and not _iguales(inst, esq["const"]):
        err.append(f"{ruta}: no es el valor fijo esperado")
    for clave in ("allOf",):
        for sub in esq.get(clave) or []:
            _val(inst, sub, raiz, ruta, prof + 1, err)
    for clave, exacto in (("anyOf", False), ("oneOf", True)):
        subs = esq.get(clave)
        if isinstance(subs, list) and subs:
            n = sum(1 for s in subs if not _sub_errores(inst, s, raiz, ruta, prof + 1))
            if n == 0 or (exacto and n > 1):
                err.append(f"{ruta}: no cumple {clave}")
    if "not" in esq and not _sub_errores(inst, esq["not"], raiz, ruta, prof + 1):
        err.append(f"{ruta}: cumple un esquema prohibido")
    if isinstance(inst, dict):
        props = esq.get("properties") if isinstance(esq.get("properties"), dict) else {}
        for r in esq.get("required") or []:
            if isinstance(r, str) and r not in inst:
                err.append(f"{ruta}: falta «{r[:40]}»")
        for k, v in inst.items():
            if k in props:
                _val(v, props[k], raiz, f"{ruta}.{str(k)[:40]}", prof + 1, err)
            elif esq.get("additionalProperties") is False:
                err.append(f"{ruta}: propiedad no permitida «{str(k)[:40]}»")
            elif isinstance(esq.get("additionalProperties"), dict):
                _val(v, esq["additionalProperties"], raiz, f"{ruta}.{str(k)[:40]}", prof + 1, err)
        if isinstance(esq.get("minProperties"), int) and len(inst) < esq["minProperties"]:
            err.append(f"{ruta}: pocas propiedades")
        if isinstance(esq.get("maxProperties"), int) and len(inst) > esq["maxProperties"]:
            err.append(f"{ruta}: demasiadas propiedades")
    elif isinstance(inst, list):
        if isinstance(esq.get("items"), (dict, bool)):
            for i, v in enumerate(inst[:200]):
                _val(v, esq["items"], raiz, f"{ruta}[{i}]", prof + 1, err)
        if isinstance(esq.get("minItems"), int) and len(inst) < esq["minItems"]:
            err.append(f"{ruta}: pocos elementos")
        if isinstance(esq.get("maxItems"), int) and len(inst) > esq["maxItems"]:
            err.append(f"{ruta}: demasiados elementos")
    elif isinstance(inst, str):
        if isinstance(esq.get("minLength"), int) and len(inst) < esq["minLength"]:
            err.append(f"{ruta}: demasiado corto")
        if isinstance(esq.get("maxLength"), int) and len(inst) > esq["maxLength"]:
            err.append(f"{ruta}: demasiado largo")
    elif isinstance(inst, (int, float)) and not isinstance(inst, bool):
        for clave, malo in (("minimum", lambda x, y: x < y), ("maximum", lambda x, y: x > y),
                            ("exclusiveMinimum", lambda x, y: x <= y), ("exclusiveMaximum", lambda x, y: x >= y)):
            lim = esq.get(clave)
            if isinstance(lim, (int, float)) and not isinstance(lim, bool) and malo(inst, lim):
                err.append(f"{ruta}: fuera de rango ({clave})")


def _sub_errores(inst, esq, raiz, ruta, prof) -> list[str]:
    e: list[str] = []
    _val(inst, esq, raiz, ruta, prof, e)
    return e


def validate(instance, schema) -> list[str]:
    """Lista de incumplimientos (vacía = cumple). Nunca incluye los valores recibidos, solo rutas y motivos."""
    err: list[str] = []
    try:
        _val(instance, schema, schema, "$", 0, err)
    except RecursionError:
        err.append("$: esquema recursivo")
    return err[:_MAX_ERRORS]


def check_structured(output_schema, structured, *, is_error: bool = False) -> str:
    """Motivo de rechazo ('' = se puede entregar al modelo). Solo aplica si la herramienta DECLARÓ `outputSchema`.
    Un resultado con `isError` no se valida (los errores de ejecución no tienen por qué seguir el esquema)."""
    if is_error or not isinstance(output_schema, dict) or not output_schema:
        return ""
    if structured is None:
        return "la herramienta declara outputSchema y el servidor no devolvió structuredContent"
    if not isinstance(structured, dict):
        return "structuredContent debe ser un objeto JSON"
    err = validate(structured, output_schema)
    return ("structuredContent incumple el outputSchema: " + "; ".join(err[:4])) if err else ""
