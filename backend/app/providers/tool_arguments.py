"""coerce.py — coerción local de argumentos ANTES de fallar (§4.18-3, F57) y errores con ejemplo válido.

Un modelo local pequeño falla por detalles, no por no entender la tarea: `"3"` en vez de `3`, `file_path` en vez de `path`,
la ruta absoluta del proyecto en vez de la relativa. Se arregla lo que se puede arreglar sin ambigüedad y se devuelve lo
corregido (`notes`) para que la interfaz y el registro lo muestren. Lo que no se puede arreglar sube como `ToolArgError`
con QUÉ corregir y un EJEMPLO VÁLIDO (un solo reintento; no se confía en más: recuperan poco).
"""
from __future__ import annotations

import difflib
import json
import re
from datetime import datetime
from pathlib import Path

# sinónimos documentados de nombres de parámetro (sólo si el canónico existe en la herramienta y no vino)
SYNONYMS: dict[str, tuple[str, ...]] = {
    "path": ("file_path", "filepath", "filename", "file", "file_name", "ruta", "archivo", "fichero", "directory", "dir", "folder"),
    "content": ("text", "contents", "body", "contenido", "texto", "data"),
    "find": ("old", "old_string", "old_str", "search", "buscar", "texto_viejo"),
    "replace": ("new", "new_string", "new_str", "replacement", "reemplazo", "reemplazar", "texto_nuevo"),
    "query": ("q", "search", "consulta", "busqueda", "búsqueda", "keywords", "term"),
    "pattern": ("glob", "patron", "patrón"),
    "src": ("source", "from", "origen", "desde"),
    "dst": ("dest", "destination", "to", "destino", "hasta"),
    "url": ("link", "enlace", "uri"),
    "limit": ("max_lines", "lines", "n_lines", "limite", "límite", "maximo", "máximo", "max"),
    # LOTE-R5-EVAL: nombres en español de los parámetros del banco tools (solo si el canónico existe y no vino)
    "minutes": ("minutos", "mins", "min"),
    "city": ("ciudad", "lugar", "localidad"),
    "k": ("top_k", "n", "max_results", "limit_results"),
}
PATH_KEYS = {"path", "src", "dst"}
_TRUE, _FALSE = {"true", "sí", "si", "yes", "1", "verdadero"}, {"false", "no", "0", "falso"}


class Coerced:
    def __init__(self, args: dict, notes: list[str], suggestions: dict[str, str] | None = None):
        self.args, self.notes = args, notes
        self.suggestions = suggestions or {}      # AND-46: argumento desconocido → parámetro parecido (SOLO sugerencia, nunca se aplica)


def _sample(name: str, spec: dict):
    t = spec.get("type", "string")
    if spec.get("enum"):
        return spec["enum"][0]
    if name in ("path", "src", "dst"):
        return {"path": "carpeta/archivo.txt", "src": "carpeta/origen.txt", "dst": "carpeta/destino.txt"}[name]
    if t == "integer":
        return 1
    if t == "number":
        return 1.0
    if t == "boolean":
        return True
    if t == "array":
        return ["valor"]
    if t == "object":
        return {}
    return {"query": "texto a buscar", "pattern": "*.py", "content": "texto del archivo", "find": "texto exacto",
            "replace": "texto nuevo", "url": "https://ejemplo.com/pagina"}.get(name, "valor")


def example_args(parameters: dict) -> dict:
    """Argumentos mínimos válidos (los obligatorios; si no hay, el primero) — también para el ejemplo por herramienta del modo
    structured (HARNESS-RONDA2)."""
    props = parameters.get("properties", {})
    req = parameters.get("required", []) or list(props)[:1]
    return {k: _sample(k, props.get(k, {})) for k in req}


def example_for(tool_name: str, parameters: dict, base: dict | None = None) -> str:
    """AUDIT-TC-10: con `base` (lo que el modelo SÍ mandó bien) el ejemplo conserva sus valores y solo rellena lo que falta: los
    modelos pequeños copian el ejemplo literal (26-nov: phi3.5 leyó «carpeta/archivo.txt», el valor de muestra, 5 veces)."""
    ej = example_args(parameters)
    props = parameters.get("properties", {})
    if isinstance(base, dict):
        ej = {**ej, **{k: v for k, v in base.items() if k in props and _tipo_ok(v, props[k]) and v not in ("", None)}}
    return f"{tool_name} " + json.dumps(ej, ensure_ascii=False, default=str)


# AUDIT-TC-06: valores de muestra de `_sample` que un modelo pequeño copia tal cual como si fueran reales (26-nov, phi3.5).
PLACEHOLDER_PATHS = {"carpeta/archivo.txt", "carpeta/origen.txt", "carpeta/destino.txt", "ruta/a/el/archivo.py",
                     "ruta/al/archivo.py", "ruta/al/archivo.txt", "path/to/file.py", "path/to/file.txt", "path/to/file"}


def normalize_tool_name(name, names) -> str | None:
    """AUDIT-TC-11: nombre de herramienta con variaciones de formato (`functions.read_file`, `readFile`, `read-file`, `Read_File`) →
    el nombre visible, SOLO si hay exactamente uno que coincide. Nunca traduce ni adivina por parecido (eso lo decide el modelo con
    la lista que da el error)."""
    nombres = list(names or [])
    if not isinstance(name, str) or not name.strip():
        return None
    if name in nombres:
        return name
    n = name.strip()
    for pre in ("functions.", "function.", "tools.", "tool.", "default_api."):
        if n.lower().startswith(pre):
            n = n[len(pre):]
    n = re.sub(r"(?<=[a-z0-9])([A-Z])", r"_\1", n).lower().replace("-", "_").replace(" ", "_").strip("_")
    cands = [x for x in nombres if x.lower() == n]
    return cands[0] if len(cands) == 1 else None


_WRAPPERS = ("arguments", "args", "parameters", "params", "input", "kwargs")


def unwrap_args(args, notes: list[str], tool_name: str | None = None):
    """HARNESS-RONDA2: argumentos como cadena JSON (`'{"path": "a"}'`) o envueltos (`{"arguments": {...}}`) → el objeto de dentro.
    LOTE-R5-EVAL: también envueltos en el NOMBRE de la herramienta (`{"set_timer": {"minutes": 5}}`), la llamada entera dentro de los
    argumentos (`{"name": "set_timer", "arguments": {...}}`), una lista con un solo objeto (`[{"minutes": 5}]`) y pares nombre/valor
    (`[{"name": "minutes", "value": 5}]`)."""
    if isinstance(args, str) and args.strip().startswith(("{", "[")):
        try:
            d = json.loads(args)
        except ValueError:
            return args
        if isinstance(d, (dict, list)):
            notes.append("argumentos como cadena JSON → objeto")
            args = d
    if isinstance(args, list):
        if args and all(isinstance(x, dict) and set(x) == {"name", "value"} and isinstance(x["name"], str) for x in args):
            notes.append("argumentos como pares nombre/valor → objeto")
            return {x["name"]: x["value"] for x in args}
        if len(args) == 1 and isinstance(args[0], dict):
            notes.append("argumentos en una lista de un elemento → objeto")
            args = args[0]
        else:
            return args
    if isinstance(args, dict) and tool_name and set(args) <= {"name", "arguments", "parameters", "args", "input"} \
            and args.get("name") == tool_name and len(args) == 2:
        inner = next(v for k, v in args.items() if k != "name")
        if isinstance(inner, dict):
            notes.append("la llamada entera venía dentro de los argumentos → objeto")
            return inner
    if isinstance(args, dict) and len(args) == 1:
        (k, v), = args.items()
        if (k in _WRAPPERS or (tool_name and k == tool_name)) and isinstance(v, dict):
            notes.append(f"argumentos envueltos en «{k}» → objeto")
            return v
    return args


_TAG = r"</?(?:parameter|function|tool_call|arg_value|arg_key)(?:=[^>]*)?>"
_XML_RESTO = re.compile(rf"^(?:\s*{_TAG})+\s*|(?:\s*{_TAG})+\s*$", re.I)     # solo al principio o al final: nunca dentro


def _limpiar_clave(k) -> str:
    """LOTE-R5-EVAL: claves con restos del formato XML de llamada (`parameter=minutes`, `<parameter=path>`), comillas o espacios."""
    t = str(k).strip().strip("\"'`").strip()
    m = re.fullmatch(r"<?\s*(?:parameter|param|arg)\s*=\s*([\w.\-]+)\s*>?", t, re.I)
    return m.group(1) if m else t


def _limpiar_valor(v):
    """LOTE-R5-EVAL: cadena con restos XML (`"5</parameter>"`) o con comillas JSON de más (`"\\"hola.txt\\""`) → el valor limpio."""
    if not isinstance(v, str):
        return v
    t = _XML_RESTO.sub("", v) if _XML_RESTO.search(v) else v
    s = t.strip()
    if len(s) >= 2 and s[0] == s[-1] == '"':
        try:
            d = json.loads(s)
            if isinstance(d, str):
                return d
        except ValueError:
            pass
    return t if t != v else v


def _to_type(value, spec: dict, key: str, notes: list[str]):
    t = spec.get("type")
    if t is None or not isinstance(t, str):
        return value
    ok = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}.get(t)
    if ok is None:
        return value
    if t in ("integer", "number") and isinstance(value, bool):
        return value                                   # bool no es número: que lo rechace la validación
    if isinstance(value, ok):
        return value
    v = value
    try:
        if t == "integer":
            if isinstance(v, float) and v == int(v):
                v = int(v)
            elif isinstance(v, str) and re.fullmatch(r"\s*-?\d+\s*", v):
                v = int(v)
            elif isinstance(v, str) and re.fullmatch(r"\s*-?\d+\.0+\s*", v):
                v = int(float(v))
            elif isinstance(v, str) and re.fullmatch(r"\s*-?\d+\s*[^\W\d_]{1,12}\.?\s*", v):
                v = int(re.match(r"\s*(-?\d+)", v).group(1))         # HARNESS-RONDA2: «5 minutes», «10 min» → 5, 10
            else:
                return value
        elif t == "number":
            if isinstance(v, str) and re.fullmatch(r"\s*-?\d+(?:[.,]\d+)?\s*[^\W\d_]{1,12}\.?\s*", v):
                v = re.match(r"\s*(-?\d+(?:[.,]\d+)?)", v).group(1)
            v = float(v.replace(",", ".")) if isinstance(v, str) else float(v)
        elif t == "boolean":
            s = str(v).strip().lower()
            if s in _TRUE:
                v = True
            elif s in _FALSE:
                v = False
            else:
                return value
        elif t == "string":
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                v = str(v)
            elif isinstance(v, list) and all(isinstance(x, str) for x in v):
                v = "\n".join(v)
            else:
                return value
        elif t == "array":
            if isinstance(v, str):
                s = v.strip()
                v = json.loads(s) if s.startswith("[") else [x for x in (p.strip() for p in s.split(",")) if x]
            else:
                v = [v]
            if not isinstance(v, list):
                return value
        elif t == "object":
            v = json.loads(v) if isinstance(v, str) and v.strip().startswith("{") else value
            if not isinstance(v, dict):
                return value
    except (ValueError, TypeError):
        return value
    notes.append(f"«{key}»: {type(value).__name__} → {t}")
    return v


def _rel_path(value: str, root: Path | None, notes: list[str], key: str) -> str:
    v = value.strip().replace("\\", "/")
    while v.startswith("./"):
        v = v[2:]
    if root is not None:
        r = str(root).replace("\\", "/").rstrip("/")
        if v == r or v.startswith(r + "/") or v.lower().startswith(r.lower() + "/"):
            v = v[len(r):].lstrip("/")                 # ruta absoluta DENTRO del proyecto → relativa (poka-yoke)
            notes.append(f"«{key}»: ruta absoluta del proyecto → relativa")
        elif v.startswith("/") or re.match(r"^[A-Za-z]:/", v):
            # Ruta absoluta con OTRA raíz (p. ej. el usuario mal escrito: /Users/anna/... en vez de
            # /Users/ana/...). Solo si el nombre de la carpeta del proyecto aparece UNA vez como
            # carpeta completa, lo que sigue es la ruta relativa. El guard de workspace valida después igual.
            nombre = r.rsplit("/", 1)[-1]
            partes = v.split("/")
            idx = [i for i, parte in enumerate(partes) if parte == nombre and i > 0]
            resto = partes[idx[0] + 1:] if len(idx) == 1 else []
            if nombre and resto and all(resto) and ".." not in resto:
                v = "/".join(resto)
                notes.append(f"«{key}»: ruta absoluta con otra raíz → relativa al proyecto (carpeta «{nombre}»)")
    if v != value:
        if not notes or not notes[-1].startswith(f"«{key}»"):
            notes.append(f"«{key}»: ruta normalizada")
    return v


def coerce_args(tool_name: str, parameters: dict, args: dict, *, root: Path | None = None) -> Coerced:
    """Devuelve los argumentos corregidos y las notas de lo que se tocó. No valida obligatorios (eso lo hace el registro)."""
    props: dict = parameters.get("properties", {})
    notes: list[str] = []
    out: dict = {}
    desconocidos: dict = {}
    args = unwrap_args(args, notes, tool_name)
    if not isinstance(args, dict):
        return Coerced(args, notes)
    if tool_name == "read_file" and isinstance(args.get("path"), list) and 2 <= len(args["path"]) <= 6 and all(isinstance(x, str) and x.strip() for x in args["path"]):
        args = {**args, "path": "\n".join(x.strip() for x in args["path"])}      # 5-dic: «path»: ["a.txt","b.txt"] → varios archivos (lo resuelve read_file)
        notes.append("«path»: lista de archivos → lectura de varios")
    limpio: dict = {}
    for k, v in args.items():                         # LOTE-R5-EVAL: claves y valores con restos de formato
        k2 = _limpiar_clave(k)
        if k2 not in props:
            k2 = next((p for p in props if p.lower() == k2.lower()), k2)
        v2 = _limpiar_valor(v)
        if v2 is None and k2 in props and k2 not in (parameters.get("required") or []) and not _admite_null(props[k2]):
            notes.append(f"«{k2}»: null en un parámetro opcional → omitido")       # AND-46: null ≠ valor; opcional + null = no enviado
            continue
        if k2 != k:
            notes.append(f"clave «{k}» → «{k2}»")
        if v2 is not v and v2 != v:
            notes.append(f"«{k2}»: restos de formato quitados")
        if isinstance(v2, list) and len(v2) == 1 and k2 in props and props[k2].get("type") in ("integer", "number", "string", "boolean") \
                and not isinstance(v2[0], (list, dict)):
            notes.append(f"«{k2}»: lista de un elemento → valor")
            v2 = v2[0]
        if k2 in limpio:                              # dos claves que se limpian igual: no se adivina
            k2 = k
        limpio[k2] = v2
    args = limpio
    for k, v in args.items():
        if k in props:
            out[k] = v
            continue
        canon = next((c for c, syns in SYNONYMS.items() if c in props and k.lower() in syns and c not in args and c not in out), None)
        if canon:
            out[canon] = v
            notes.append(f"«{k}» → «{canon}»")
        else:
            desconocidos[k] = v
    # HARNESS-RONDA2: un único obligatorio que falta + un único argumento desconocido de tipo compatible → es ese (p. ej.
    # set_timer {"duration": 5} → {"minutes": 5}). Con dos candidatos es ambiguo y no se toca.
    faltan = [r for r in parameters.get("required", []) or [] if r not in out and r in props]
    if len(faltan) == 1 and len(desconocidos) == 1:
        (k, v), = desconocidos.items()
        prueba: list[str] = []
        conv = _to_type(v, props[faltan[0]], faltan[0], prueba)
        if _tipo_ok(conv, props[faltan[0]]):
            out[faltan[0]] = v
            notes.append(f"«{k}» → «{faltan[0]}» (único obligatorio que faltaba)")
            desconocidos = {}
    sugerencias: dict[str, str] = {}
    libres = [p for p in props if p not in out]
    for k in desconocidos:
        notes.append(f"«{k}» ignorado (la herramienta no lo tiene)")
        cerca = difflib.get_close_matches(str(k).lower(), [p.lower() for p in libres], n=1, cutoff=0.75)
        if cerca:
            sugerencias[k] = next(p for p in libres if p.lower() == cerca[0])
    for k, spec in props.items():
        if k in out:
            out[k] = _to_type(out[k], spec, k, notes)
            if isinstance(out[k], str) and spec.get("enum") and out[k] not in spec["enum"]:
                igual = [e for e in spec["enum"] if isinstance(e, str) and e.lower() == out[k].strip().lower()]
                if len(igual) == 1:                                   # HARNESS-RONDA2: enum sin distinguir mayúsculas
                    notes.append(f"«{k}»: «{out[k]}» → «{igual[0]}» (enum)")
                    out[k] = igual[0]
            if k in PATH_KEYS and isinstance(out[k], str):
                out[k] = _rel_path(out[k], root, notes, k)
        elif "default" in spec:
            out[k] = spec["default"]
    if tool_name == "thread_checklist" and isinstance(out.get("text"), str):
        text = out["text"]
        if "\n" not in text and re.search(r"\\n(?:[✓✱○]|\[[ x~]\]) +\S", text):
            out["text"] = re.sub(r"(?:\\n)+(?=(?:[✓✱○]|\[[ x~]\]) +\S)",
                                 lambda m: "\n" * (len(m[0]) // 2), text)
            notes.append("Pasos de la lista separados por saltos de línea")
    return Coerced(out, notes, sugerencias)


def _admite_null(spec: dict) -> bool:
    t = spec.get("type")
    return bool(spec.get("nullable")) or t == "null" or (isinstance(t, list) and "null" in t)


def _tipo_ok(v, spec: dict) -> bool:
    t = spec.get("type")
    py = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}.get(t) if isinstance(t, str) else None
    if py is None:
        return True
    return isinstance(v, py) and not (t in ("integer", "number") and isinstance(v, bool))


def type_problems(tool_name: str, parameters: dict, args: dict) -> list[str]:
    """Tipos que siguen mal tras la coerción (qué corregir). AND-46: null explícito ≠ omitido y enum desconocido con sugerencia."""
    names = {"string": "texto", "integer": "número entero", "number": "número", "boolean": "true/false", "array": "lista",
             "object": "objeto"}
    py = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}
    out = []
    req = parameters.get("required") or []
    for k, spec in parameters.get("properties", {}).items():
        t = spec.get("type")
        if k in args and isinstance(t, str) and t in py:
            v = args[k]
            if v is None:
                out.append(f"«{k}» es null y es obligatorio: dale un valor" if k in req
                           else f"«{k}» es null: omítelo si no lo necesitas")
            elif (t in ("integer", "number") and isinstance(v, bool)) or not isinstance(v, py[t]):
                out.append(f"«{k}» debe ser {names[t]}")
            elif spec.get("enum") and v not in spec["enum"]:
                cerca = difflib.get_close_matches(str(v).lower(), [str(e).lower() for e in spec["enum"]], n=1, cutoff=0.6) \
                    if isinstance(v, str) else []
                sug = next((str(e) for e in spec["enum"] if str(e).lower() == cerca[0]), None) if cerca else None
                out.append(f"«{k}» debe ser uno de {', '.join(map(str, spec['enum']))}" + (f" (¿quisiste decir «{sug}»?)" if sug else ""))
    return out


# ── AND-46: reglas de negocio genéricas (sin conocer la herramienta) ────────────────────────────────────────────────
_INI = {"start", "from", "begin", "since", "desde", "inicio", "after", "min", "minimum"}
_FIN = {"end", "to", "until", "hasta", "fin", "before", "max", "maximum"}


def _iso(v) -> datetime | None:
    if not isinstance(v, str) or not re.match(r"^\d{4}-\d{2}-\d{2}", v.strip()):
        return None
    try:
        return datetime.fromisoformat(v.strip().replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def _stem(name: str) -> tuple[str, str | None]:
    """(raíz, 'ini'|'fin'|None): «start_date» → («date», ini); «dateTo» → («date», fin)."""
    partes = [p.lower() for p in re.split(r"[_\-\s]+|(?<=[a-z0-9])(?=[A-Z])", name) if p]
    lado = next((("ini" if p in _INI else "fin") for p in partes if p in _INI or p in _FIN), None)
    return "_".join(p for p in partes if p not in _INI and p not in _FIN), lado


def semantic_problems(tool_name: str, parameters: dict, args: dict) -> list[str]:
    """AND-46: rangos y fechas que los tipos no ven. Mensajes compactos con el campo (sin repetir valores: pueden ser sensibles).
    Solo reglas inequívocas: fecha mal formada si el esquema la declara (`format: date|date-time`); inicio > fin entre pares
    nombrados (start/end, from/to, desde/hasta, min/max) cuando AMBOS valores son fechas ISO o números; minimum/maximum/minLength."""
    props = parameters.get("properties", {})
    out: list[str] = []
    for k, spec in props.items():
        if k not in args or args[k] is None:
            continue
        v = args[k]
        if spec.get("format") in ("date", "date-time") and isinstance(v, str) and _iso(v) is None:
            out.append(f"«{k}» no es una fecha ISO válida (AAAA-MM-DD o AAAA-MM-DDThh:mm)")
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            if isinstance(spec.get("minimum"), (int, float)) and v < spec["minimum"]:
                out.append(f"«{k}» debe ser ≥ {spec['minimum']}")
            if isinstance(spec.get("maximum"), (int, float)) and v > spec["maximum"]:
                out.append(f"«{k}» debe ser ≤ {spec['maximum']}")
        if isinstance(v, str):
            if isinstance(spec.get("minLength"), int) and len(v) < spec["minLength"]:
                out.append(f"«{k}» es demasiado corto (mínimo {spec['minLength']} caracteres)")
            if isinstance(spec.get("maxLength"), int) and len(v) > spec["maxLength"]:
                out.append(f"«{k}» es demasiado largo (máximo {spec['maxLength']} caracteres)")
    por_raiz: dict[str, dict[str, str]] = {}
    for k in props:
        if k in args and args[k] is not None:
            raiz, lado = _stem(k)
            if lado:
                por_raiz.setdefault(raiz, {})[lado] = k
    for raiz, par in por_raiz.items():
        if "ini" not in par or "fin" not in par:
            continue
        a, b = args[par["ini"]], args[par["fin"]]
        fa, fb = _iso(a), _iso(b)
        if fa and fb:
            if fa > fb:
                out.append(f"«{par['fin']}» es anterior a «{par['ini']}»: el rango de fechas es incompatible")
        elif all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in (a, b)) and a > b:
            out.append(f"«{par['ini']}» es mayor que «{par['fin']}»: el rango es incompatible")
    return out


def validate_args(tool_name: str, parameters: dict, args: dict) -> list[str]:
    """Tipos/enum + reglas semánticas. Punto único para el registro integrado y la caja diferida (AND-46)."""
    prob = type_problems(tool_name, parameters, args)
    return prob + [p for p in semantic_problems(tool_name, parameters, args) if p not in prob]


def suggestion_text(suggestions: dict[str, str]) -> str:
    """AND-46: «¿“duracion” era “minutes”?» — solo sugerencia al modelo; el argumento NO se reasigna por parecido."""
    return " ".join(f"¿«{k}» era «{v}»?" for k, v in list(suggestions.items())[:3])
