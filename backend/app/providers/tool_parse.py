"""tool_parse.py — lectura TOLERANTE de las llamadas a herramientas que escriben los modelos (sacado de loop.py, AUDIT-TC-01/02).

Modo structured (`parse_structured`) y llamadas descritas en texto (`rescue_calls`): JSON estricto, bloques ```json```, <tool_call>,
comillas simples, comas finales, varias llamadas seguidas, JSON suelto en la frase, estilo Python (```tool_code```) y XML <function=…>.
Nada se ejecuta al leer (json / ast.literal_eval); lo leído pasa después por la reparación de argumentos y por los permisos.
`loop.py` re-exporta todo lo público para no romper a quien lo importa de allí.
"""
from __future__ import annotations

import json
import re
from app.providers.turn import ModelReply

MAX_CALLS_PER_ROUND = 8
MAX_PARSE_CHARS = 200_000       # AME-043: tope de texto que se intenta leer como llamada (json / ast); más largo = es prosa, no una llamada
MAX_SCAN_ATTEMPTS = 64          # AME-043: tope de «{» candidatos probados con raw_decode por texto (evita coste cuadrático)


def strip_fence(texto: str) -> str:
    """Quita UN bloque ``` que envuelva todo el texto (los modelos lo ponen aunque se les pida que no)."""
    t = texto or ""
    m = re.match(r"^\s*```[\w+-]*[ \t]*\n(.*?)\n?```\s*$", t, re.S)
    return m.group(1) + ("\n" if t.rstrip().endswith("```") and not m.group(1).endswith("\n") else "") if m else t


_THINK_RE = re.compile(r"<think>.*?</think>", re.S)
_THINK_ANY_RE = re.compile(r"<(think|thinking)>.*?</\1>", re.S)
_RESCATE_BLOQUE_RE = re.compile(r"```([\w-]*)[ \t]*\n(.*?)\n?```|<tool_call>(.*?)</tool_call>", re.S)
_FENCE_LLAMADA = ("", "json", "json5", "tool_call", "tool", "tool_code", "function_call")     # nunca ```python (código de respuesta)
_XML_FUNC_RE = re.compile(r"<function=([\w.\-]+)>(.*?)</function>", re.S)
_XML_PARAM_RE = re.compile(r"<parameter=([\w.\-]+)>\s*(.*?)\s*</parameter>", re.S)


def sin_think(texto: str) -> str:
    """Quita el razonamiento (<think>…</think>, <thinking>…</thinking>) antes de parsear; no cuenta como texto final. Un <think>
    sin cerrar AL PRINCIPIO (respuesta cortada mientras razonaba) se quita entero."""
    t = _THINK_ANY_RE.sub("", texto or "")
    m = re.match(r"^\s*<think(?:ing)?>", t)
    return "" if m else t


def _primer_objeto(texto: str):
    """Primer objeto JSON válido del texto (tolera prosa o un bloque ``` alrededor). None si no hay."""
    dec = json.JSONDecoder()
    for n, m in enumerate(re.finditer(r"\{", texto or "")):
        if n >= MAX_SCAN_ATTEMPTS:
            break
        try:
            obj, _ = dec.raw_decode(texto, m.start())
        except (ValueError, RecursionError):
            continue
        return obj
    return None


def parse_structured(content: str) -> ModelReply:
    limpio = sin_think(content or "").strip()
    if len(limpio) > MAX_PARSE_CHARS:                       # AME-043: tope antes de json/AST
        return ModelReply(content=content or "")
    try:
        data = json.loads(limpio)
    except (ValueError, TypeError, RecursionError):
        data = _primer_objeto(strip_fence(limpio))          # HARNESS-RONDA2: ```json …```, o JSON + una frase detrás
        if data is None:
            objs = _cargar_tolerante(strip_fence(limpio))   # AUDIT-TC-02: comillas simples, comas finales
            data = objs[0] if len(objs) == 1 else (objs or None)
        if not (isinstance(data, dict) and ("tool_calls" in data or "message" in data or _como_llamada(data))) \
                and not (isinstance(data, list) and data and all(_como_llamada(x) for x in data)):
            return ModelReply(content=content or "")
    # AUDIT-TC-02: formas que escapan de la gramática (o de modelos sin ella): la llamada suelta {"name", "arguments"}, una lista de
    # llamadas, `tool_calls` como objeto y elementos al estilo OpenAI ({"function": {...}}) o {"tool", "args"}.
    if isinstance(data, list):
        calls = [c for c in (_como_llamada(x) for x in data) if c]
        return ModelReply(content="" if calls else (content or ""), tool_calls=calls) if calls else ModelReply(content=content or "")
    if not isinstance(data, dict):
        return ModelReply(content=content or "")
    if "tool_calls" not in data and "message" not in data:
        c = _como_llamada(data)
        return ModelReply(content="", tool_calls=[c]) if c else ModelReply(content=content or "")
    tc = data.get("tool_calls") or []
    tc = [tc] if isinstance(tc, dict) else tc if isinstance(tc, list) else []
    calls = [c for c in (_como_llamada(x) for x in tc) if c]
    return ModelReply(content=str(data.get("message") or ""), tool_calls=calls)


def parse_structured_rescatando(content: str, nombres: set[str], eco_de: list[str] | None = None) -> ModelReply:
    """AUDIT-TC-02: `parse_structured` + el MISMO rescate que en native cuando no hay `tool_calls` (la llamada escrita DENTRO de
    "message" con tool_calls=[] — sin_llamada en structured, 26-nov — o una respuesta fuera de la gramática). Solo herramientas
    visibles; mismos permisos. `recuperadas` > 0 si salió del rescate. Contrato único: bucle, banco tools y suites propias."""
    reply = parse_structured(content)
    reply.recuperadas = 0
    if not reply.tool_calls and reply.content:
        calls = rescue_calls(reply.content, nombres, eco_de)
        if calls:
            reply = ModelReply(content="", tool_calls=calls)
            reply.recuperadas = len(calls)
    return reply


def textos_no_del_modelo(messages: list[dict]) -> list[str]:
    """SA4-01: resultados de herramientas del historial (rol `tool`, o el mensaje «Resultados de las herramientas» del modo
    structured): lo que el modelo LEYÓ, no lo que escribió. Lo que el usuario escribe no entra (pedir una llamada es legítimo)."""
    out = []
    for m in messages or []:
        c = m.get("content")
        if isinstance(c, str) and c and (m.get("role") == "tool"
                                         or (m.get("role") == "user" and c.startswith("Resultados de las herramientas"))):
            out.append(c)
    return out


def _como_llamada(x) -> dict | None:
    """{"name", "arguments"} de un objeto con forma de llamada (nombre en name/tool/tool_name, o dentro de "function"; argumentos en
    arguments/args/parameters/input, también como cadena JSON). None si no lo es. No mira si la herramienta existe."""
    if not isinstance(x, dict):
        return None
    fn = x.get("function") if isinstance(x.get("function"), dict) else x
    nombre = next((fn.get(k) for k in ("name", "tool", "tool_name") if isinstance(fn.get(k), str) and fn.get(k).strip()), None)
    if nombre is None:
        return None
    args = next((fn[k] for k in ("arguments", "args", "parameters", "input") if k in fn), {})
    if isinstance(args, str):
        try:
            args = json.loads(args) if args.strip() else {}
        except (ValueError, RecursionError):
            pass                                              # la reparación de argumentos del registro decide (y explica)
    return {"name": nombre.strip(), "arguments": args if args is not None else {}}


def _cargar_tolerante(texto: str) -> list:
    """AUDIT-TC-01: objetos de un bloque que no es JSON estricto: comas finales, comillas simples / literales de Python (sin ejecutar
    nada: `ast.literal_eval`) y VARIOS objetos seguidos (uno por línea o pegados). Lista vacía si no hay nada legible."""
    t = (texto or "").strip()
    if not t or len(t) > 200_000:
        return []
    try:
        return [json.loads(t)]
    except (ValueError, RecursionError):
        pass
    sin_comas = re.sub(r",\s*([}\]])", r"\1", t)
    try:
        return [json.loads(sin_comas)]
    except (ValueError, RecursionError):
        pass
    import ast
    try:
        v = ast.literal_eval(t)
        if isinstance(v, (dict, list)):
            return [v]
    except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
        pass
    dec, out, i, intentos = json.JSONDecoder(), [], 0, 0
    while i < len(sin_comas):
        j = sin_comas.find("{", i)
        if j < 0:
            break
        try:
            obj, fin = dec.raw_decode(sin_comas, j)
        except (ValueError, RecursionError):
            i = j + 1
            intentos += 1
            if intentos >= MAX_SCAN_ATTEMPTS:
                break
            continue
        out.append(obj)
        i = fin
    return out


def _llamadas_xml(c: str) -> list[dict]:
    """AUDIT-TC-01: formato XML de llamada (`<function=get_weather><parameter=city>Roma</parameter></function>`, Qwen3-Coder y
    otros). Los valores van como texto: la reparación de argumentos los convierte al tipo del esquema."""
    return [{"name": m.group(1), "arguments": {k: v for k, v in _XML_PARAM_RE.findall(m.group(2))}} for m in _XML_FUNC_RE.finditer(c)]


def _llamadas_python(c: str) -> list[dict]:
    """AUDIT-TC-01: llamadas al estilo Python (```tool_code\nget_weather(city="Roma")```, el formato documentado de Gemma). Solo si
    TODO el bloque son llamadas sueltas con argumentos por nombre y valores LITERALES (ast, nada se ejecuta)."""
    import ast
    if len(c) > MAX_PARSE_CHARS:
        return []
    try:
        arbol = ast.parse(c.strip(), mode="exec")
    except (SyntaxError, ValueError, MemoryError, RecursionError):
        return []
    out = []
    for st in arbol.body:
        if not (isinstance(st, ast.Expr) and isinstance(st.value, ast.Call)) or st.value.args:
            return []
        f = st.value.func
        nombre = f.id if isinstance(f, ast.Name) else (f"{f.value.id}.{f.attr}" if isinstance(f, ast.Attribute)
                                                        and isinstance(f.value, ast.Name) else None)
        if nombre is None or any(k.arg is None for k in st.value.keywords):
            return []
        try:
            out.append({"name": nombre, "arguments": {k.arg: ast.literal_eval(k.value) for k in st.value.keywords}})
        except (ValueError, SyntaxError, TypeError):
            return []
    return out


def _sin_blancos(x: str) -> str:
    return re.sub(r"\s+", "", x or "")[-400_000:]


def _es_eco(crudo: str, ecos: list[str]) -> bool:
    """SA4-01: el cuerpo de la llamada rescatada aparece tal cual en un texto que no escribió el modelo."""
    n = _sin_blancos(crudo)
    return len(n) >= 8 and any(n in e for e in ecos)


def rescue_calls(texto: str, nombres: set[str], eco_de: list[str] | None = None) -> list[dict]:
    """HARNESS-RONDA2 · parser tolerante: el modelo DESCRIBE la llamada en texto (bloque ```json```, <tool_call>…</tool_call> o el
    mensaje entero como JSON) en vez de usar el canal de herramientas (gemma4 en Code native: 22 % de éxito, 0 llamadas).
    AUDIT-TC-01 amplía los formatos: comillas simples, comas finales, varias llamadas en un bloque, JSON suelto dentro de una frase,
    llamadas al estilo Python (```tool_code```) y XML `<function=…>`; y el nombre con variaciones de formato (`readFile`).
    Solo se aceptan herramientas que existen y están visibles en este turno; nunca desde el razonamiento. Las llamadas rescatadas
    pasan por los mismos permisos que cualquier otra.
    SA4-01: `eco_de` = textos NO escritos por el modelo (resultados de herramientas: archivos, webs, MCP). Un bloque que aparece
    literalmente ahí es una CITA (el README o la web traían el ```json```), no una llamada: se descarta y nunca se ejecuta."""
    from app.providers.tool_arguments import normalize_tool_name
    t = sin_think(texto or "").strip()
    if not t or not nombres or len(t) > MAX_PARSE_CHARS:     # AME-043: tope antes de json/AST
        return []
    candidatos = [(etq.lower(), cuerpo) if cuerpo else ("tool_call", tc) for etq, cuerpo, tc in _RESCATE_BLOQUE_RE.findall(t)]
    if not candidatos and (t.startswith("{") and t.endswith("}") or t.startswith("[") and t.endswith("]")):
        candidatos = [("", t)]
    crudos = [c for _, c in candidatos]
    sueltos = not candidatos
    if sueltos:                                     # JSON suelto en la frase: solo objetos con forma de llamada, sin solaparse
        dec, hasta, candidatos = json.JSONDecoder(), 0, []
        for n_, m in enumerate(re.finditer(r"\{\s*\"", t)):
            if n_ >= MAX_SCAN_ATTEMPTS * 4 or len(candidatos) >= MAX_CALLS_PER_ROUND:
                break                                        # AME-043: tope de intentos
            if m.start() < hasta:
                continue
            try:
                obj, hasta_ = dec.raw_decode(t, m.start())
            except (ValueError, RecursionError):
                continue
            if _como_llamada(obj):
                candidatos.append(("", obj))
                crudos.append(t[m.start():hasta_])
                hasta = hasta_
    ecos = [_sin_blancos(x) for x in (eco_de or []) if isinstance(x, str) and x]
    out = []
    for (etq, c), crudo in zip(candidatos, crudos, strict=True):
        if etq not in _FENCE_LLAMADA:
            continue
        if ecos and _es_eco(crudo, ecos):
            continue
        objs = [c] if sueltos else _cargar_tolerante(c)
        brutas: list = []
        for d in objs:
            brutas += d if isinstance(d, list) else [d]
        llamadas = [x for x in (_como_llamada(b) for b in brutas) if x]
        if not llamadas and not sueltos:
            llamadas = _llamadas_xml(c) or (_llamadas_python(c) if etq in ("tool_code", "tool_call", "tool", "") else [])
        for x in llamadas:
            nombre = normalize_tool_name(x["name"], nombres)
            args = x["arguments"]
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except (ValueError, RecursionError):
                    continue
            if nombre and isinstance(args, dict):
                out.append({"name": nombre, "arguments": args})
    return out[:MAX_CALLS_PER_ROUND]
