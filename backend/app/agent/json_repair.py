"""json_repair.py — AND-229 (Maestro 12): reparación de JSON escrito por modelos.

Orden: 1) parser estricto; si pasa, el valor sale IDÉNTICO (nunca se «repara» un JSON válido). 2) Solo si falla y el modo es
`repair`: bloque Markdown, prosa alrededor, comentarios, comillas simples, claves sin comillas, literales de Python, comas finales
y truncados. `mode="strict"` rechaza todo lo que no sea JSON válido. Los caracteres no latinos se conservan (nada de ensure_ascii).
Reparación guiada por esquema (`apply_schema`): valores por defecto, obligatorios, escalares seguros y descartar no permitidas.
Nada se ejecuta (solo `json`). El streaming parcial (`parse_partial`) es solo para la UI: `executable` es siempre False.
Una llamada con argumentos reparados lleva `needs_approval_display=True`: el que ejecuta debe mostrarlos antes de una herramienta con
efectos (`tool_effectful_ok`).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

MAX_CHARS = 400_000
MAX_DEPTH = 500
_CADENA = re.compile(r'"(?:[^"\\]|\\.)*"', re.S)
_IDENT = re.compile(r"[^\W\d][\w$\-]*")
_PYLIT = {"True": "true", "False": "false", "None": "null", "undefined": "null", "NaN": "null"}


@dataclass
class RepairResult:
    ok: bool
    value: object = None
    repaired: bool = False
    truncated: bool = False
    notes: list[str] = field(default_factory=list)
    error: str = ""

    @property
    def needs_approval_display(self) -> bool:
        """Argumentos que NO eran JSON válido: antes de ejecutar algo con efectos hay que enseñarlos y registrarlos."""
        return self.ok and self.repaired


def _scan(s: str, notes: list[str]) -> tuple[str, bool]:
    """Normaliza a JSON desde el primer { o [ hasta que cierra el valor raíz (o se acaba el texto). → (texto, truncado)."""
    start = next((i for i, c in enumerate(s) if c in "{["), -1)
    if start < 0:
        return "", False
    if start > 0 and s[:start].strip():
        notes.append("prosa/markdown antes del JSON descartada")
    out: list[str] = []
    stack: list[str] = []
    i, n = start, len(s)
    while i < n:
        c = s[i]
        if c in "\"'":
            q, j, buf = c, i + 1, []
            if q == "'":
                notes.append("comillas simples")
            while j < n and s[j] != q:
                if s[j] == "\\" and j + 1 < n:
                    nx = s[j + 1]
                    buf.append("'" if nx == "'" else s[j:j + 2])
                    j += 2
                    continue
                ch = s[j]
                buf.append('\\"' if ch == '"' else {"\n": "\\n", "\r": "\\r", "\t": "\\t"}.get(ch, ch if ord(ch) >= 32 else " "))
                j += 1
            closed = j < n
            out.append('"' + "".join(buf) + ('"' if closed else '"'))
            if not closed:
                notes.append("cadena sin cerrar")
                return "".join(out), True
            i = j + 1
            continue
        if c == "/" and s[i:i + 2] == "//":
            notes.append("comentario")
            k = s.find("\n", i)
            i = n if k < 0 else k
            continue
        if c == "/" and s[i:i + 2] == "/*":
            notes.append("comentario")
            k = s.find("*/", i + 2)
            if k < 0:
                return "".join(out), True
            i = k + 2
            continue
        if c in "{[":
            stack.append("}" if c == "{" else "]")
            out.append(c)
        elif c in "}]":
            k = len(out) - 1
            while k >= 0 and not out[k].strip():
                k -= 1
            if k >= 0 and out[k] == ",":
                notes.append("coma final")
                del out[k:]
            if not stack or stack[-1] != c:
                notes.append("llave/corchete descuadrado")
                if stack:
                    c = stack[-1]
                else:
                    break
            stack.pop()
            out.append(c)
            if not stack:
                return "".join(out), False
        elif c.isalpha() or c in "_$":
            m = _IDENT.match(s, i)
            w = m.group(0)
            rest = s[m.end():].lstrip()
            if w in ("true", "false", "null"):
                out.append(w)
            elif w in _PYLIT:
                notes.append("literal de Python")
                out.append(_PYLIT[w])
            elif rest.startswith(":"):
                notes.append("clave sin comillas")
                out.append(json.dumps(w))
            else:
                notes.append("palabra sin comillas")
                out.append(json.dumps(w))
            i = m.end()
            continue
        else:
            out.append(c)
        i += 1
    return "".join(out), True


def _close(txt: str) -> str | None:
    """Cierra cadenas/estructuras abiertas de un texto truncado; None si no hay forma de que sea JSON."""
    stack, in_str, esc = [], False, False
    for ch in txt:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append("}" if ch == "{" else "]")
        elif ch in "}]" and stack:
            stack.pop()
    t = txt + ('"' if in_str else "")
    t = re.sub(r",\s*$", "", t.rstrip())
    if t.endswith(":"):
        t += "null"
    return t + "".join(reversed(stack))


def _loads(t: str):
    """json.loads con profundidad acotada: desde Python 3.14 el tope depende de la pila y dejaba pasar 100.000 niveles."""
    if t.count("[") + t.count("{") > MAX_DEPTH:
        hondo = 0
        for c in re.findall(r"[\[\]{}]", _CADENA.sub("", t)):
            hondo += 1 if c in "[{" else -1
            if hondo > MAX_DEPTH:
                raise RecursionError("anidamiento excesivo")
    return json.loads(t)


def parse_json(text: str, *, mode: str = "repair") -> RepairResult:
    """Estricto primero. mode: «repair» (por defecto) o «strict» (rechaza lo no válido)."""
    if not isinstance(text, str):
        return RepairResult(False, error="la entrada no es texto")
    t = text.strip()
    if len(t) > MAX_CHARS:
        return RepairResult(False, error="demasiado largo")
    try:
        return RepairResult(True, _loads(t))
    except RecursionError:
        return RepairResult(False, error="anidamiento excesivo")     # AME-043: profundidad acotada, no revienta el bucle
    except ValueError as exc:
        first = str(exc)
    if mode == "strict":
        return RepairResult(False, error=f"JSON inválido (modo estricto): {first}")
    notes: list[str] = []
    norm, trunc = _scan(t, notes)
    if not norm:
        return RepairResult(False, error="no hay JSON en el texto")
    cands = [norm] if not trunc else []
    if trunc:
        cands.append(_close(norm) or "")
        cut = norm
        for _ in range(64):                          # quitar el último elemento a medias y cerrar
            k = max(cut.rfind(","), cut.rfind("{"), cut.rfind("["))
            if k < 0:
                break
            cut = cut[:k + 1] if cut[k] != "," else cut[:k]
            cands.append(_close(cut) or "")
    for c in cands:
        try:
            v = _loads(c)
        except (ValueError, RecursionError):
            continue
        if isinstance(v, (dict, list)):
            if trunc:
                notes.append("truncado: cerrado")
            return RepairResult(True, v, repaired=True, truncated=trunc, notes=sorted(set(notes)))
    return RepairResult(False, truncated=trunc, notes=sorted(set(notes)), error=f"irreparable: {first}")


def parse_partial(text: str) -> dict:
    """Streaming: lectura best-effort para pintar en la UI. NUNCA es ejecutable (ni siquiera si parece completa)."""
    r = parse_json(text, mode="repair")
    return {"value": r.value if r.ok else None, "complete": bool(r.ok and not r.repaired), "executable": False}


# ── Reparación guiada por esquema ────────────────────────────────────────────
def _scalar(v, t: str):
    """Conversión SEGURA a un escalar; (ok, valor)."""
    if t == "string":
        return (True, v) if isinstance(v, str) else ((True, str(v)) if isinstance(v, (int, float)) and not isinstance(v, bool) else (False, v))
    if t == "integer":
        if isinstance(v, bool):
            return False, v
        if isinstance(v, int):
            return True, v
        if isinstance(v, float) and v.is_integer():
            return True, int(v)
        if isinstance(v, str) and re.fullmatch(r"\s*-?\d+\s*", v):
            return True, int(v)
        return False, v
    if t == "number":
        if isinstance(v, bool):
            return False, v
        if isinstance(v, (int, float)):
            return True, v
        if isinstance(v, str):
            try:
                return True, float(v)
            except ValueError:
                return False, v
        return False, v
    if t == "boolean":
        if isinstance(v, bool):
            return True, v
        if isinstance(v, str) and v.strip().lower() in ("true", "false"):
            return True, v.strip().lower() == "true"
        return False, v
    return True, v


def apply_schema(value, schema: dict) -> tuple[object, list[str], list[str]]:
    """→ (valor, notas, errores). Defaults, obligatorios (error si faltan), escalares seguros, descarta no permitidas."""
    notes: list[str] = []
    errors: list[str] = []
    if not isinstance(schema, dict) or schema.get("type") not in (None, "object") or not isinstance(value, dict):
        if isinstance(schema, dict) and schema.get("type") == "object":
            errors.append("se esperaba un objeto")
        return value, notes, errors
    props = schema.get("properties") or {}
    out = dict(value)
    if schema.get("additionalProperties") is False:
        for k in [k for k in out if k not in props]:
            del out[k]
            notes.append(f"propiedad «{k}» no permitida: descartada")
    for k, spec in props.items():
        if not isinstance(spec, dict):
            continue
        if k not in out:
            if "default" in spec:
                out[k] = spec["default"]
                notes.append(f"«{k}»: valor por defecto")
            continue
        t = spec.get("type")
        if isinstance(t, str) and t in ("string", "integer", "number", "boolean"):
            ok, nv = _scalar(out[k], t)
            if not ok:
                errors.append(f"«{k}» debe ser {t}")
            elif nv != out[k] or type(nv) is not type(out[k]):
                out[k] = nv
                notes.append(f"«{k}»: convertido a {t}")
        if spec.get("enum") and out[k] not in spec["enum"]:
            errors.append(f"«{k}» fuera de los valores permitidos")
    for k in schema.get("required") or []:
        if k not in out:
            errors.append(f"falta «{k}» (obligatorio)")
    return out, notes, errors


def repair_for_schema(text: str, schema: dict | None, *, mode: str = "repair") -> RepairResult:
    """JSON + esquema. Si el esquema deja errores, `ok=False` (no se ejecuta). Si algo se tocó, `repaired=True`."""
    r = parse_json(text, mode=mode)
    if not r.ok or schema is None:
        return r
    v, notes, errs = apply_schema(r.value, schema)
    if errs:
        return RepairResult(False, v, r.repaired, r.truncated, r.notes + notes, "; ".join(errs))
    return RepairResult(True, v, r.repaired or bool(notes), r.truncated, r.notes + notes)


def tool_effectful_ok(res: RepairResult, *, effectful: bool, shown_to_user: bool) -> bool:
    """¿Se puede ejecutar? Una herramienta con efectos con argumentos reparados SOLO tras mostrarlos al usuario (aprobación);
    un resultado truncado nunca se ejecuta si tiene efectos."""
    if not res.ok:
        return False
    if effectful and res.truncated:
        return False
    return not (effectful and res.repaired and not shown_to_user)
