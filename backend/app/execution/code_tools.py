"""code_tools.py — leer una función sin cargar el archivo (§4.18-9): `find_symbol` y `read_symbol`.

Python con `ast` (exacto: clases, funciones, métodos como `Clase.metodo`). JS/TS/JSX/TSX con expresiones regulares
y emparejado de llaves: es una APROXIMACIÓN (no entiende plantillas con llaves dentro de literales raros, ni
decoradores/overloads de TypeScript); si no encuentra el final, devuelve hasta 60 líneas desde el inicio y lo avisa.
"""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass

from app.execution.tools import Tool, ToolContext, ToolError, ToolRegistry, _iter_files, _obj, _str

PY_EXT, JS_EXT = {".py"}, {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"}
MAX_FILE = 600_000
MAX_SYMBOL_LINES = 200
_JS_DEF = re.compile(
    r"^\s*(?:export\s+(?:default\s+)?)?(?:(?P<kf>async\s+function\*?|function\*?)\s+(?P<nf>[\w$]+)"
    r"|(?P<kc>class)\s+(?P<nc>[\w$]+)"
    r"|(?:const|let|var)\s+(?P<nv>[\w$]+)\s*(?::[^=]+)?=\s*(?:async\s*)?(?:\([^)]*\)|[\w$]+)\s*(?::[^=]+)?=>"
    r"|(?:const|let|var)\s+(?P<nw>[\w$]+)\s*=\s*(?:async\s+)?function)")
_JS_METHOD = re.compile(r"^\s{2,}(?:static\s+|async\s+|get\s+|set\s+|public\s+|private\s+|protected\s+)*(?P<n>[\w$]+)\s*\([^;]*\)\s*(?::[^{]+)?\{\s*$")


@dataclass
class Symbol:
    name: str
    kind: str
    start: int           # línea 1-based
    end: int | None


def _py_symbols(text: str) -> list[Symbol]:
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        raise ToolError(f"el archivo Python no se puede analizar (línea {exc.lineno}): {exc.msg}") from exc
    out: list[Symbol] = []

    def visit(body, prefix=""):
        for n in body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                kind = "clase" if isinstance(n, ast.ClassDef) else ("método" if prefix else "función")
                start = min([n.lineno] + [d.lineno for d in n.decorator_list])
                out.append(Symbol(prefix + n.name, kind, start, n.end_lineno))
                if isinstance(n, ast.ClassDef):
                    visit(n.body, prefix + n.name + ".")
    visit(tree.body)
    return out


def _match_end(lines: list[str], start: int) -> int | None:
    """Línea (1-based) donde se cierra la primera llave abierta desde `start`; salta cadenas y comentarios simples."""
    primera = lines[start - 1]
    if "=>" in primera and "{" not in primera.split("=>", 1)[1]:          # arrow de una expresión
        for k in range(start - 1, min(len(lines), start + 29)):
            if lines[k].rstrip().endswith(";"):
                return k + 1
        return start
    depth, abierta, i = 0, False, start - 1
    en_bloque = False
    for ln_i in range(i, min(len(lines), i + 4000)):
        ln = lines[ln_i]
        j, q = 0, None
        while j < len(ln):
            ch, nx = ln[j], ln[j:j + 2]
            if en_bloque:
                if nx == "*/":
                    en_bloque, j = False, j + 1
            elif q:
                if ch == "\\":
                    j += 1
                elif ch == q:
                    q = None
            elif nx == "//":
                break
            elif nx == "/*":
                en_bloque, j = True, j + 1
            elif ch in "'\"`":
                q = ch
            elif ch == "{":
                depth, abierta = depth + 1, True
            elif ch == "}":
                depth -= 1
                if abierta and depth == 0:
                    return ln_i + 1
            j += 1
    return None


def _js_symbols(text: str) -> list[Symbol]:
    lines = text.splitlines()
    out: list[Symbol] = []
    clase_fin = 0
    clase_nombre = ""
    for i, ln in enumerate(lines, 1):
        m = _JS_DEF.match(ln)
        if m:
            if m.group("nc"):
                nombre, kind = m.group("nc"), "clase"
            else:
                nombre, kind = m.group("nf") or m.group("nv") or m.group("nw"), "función"
            sym = Symbol(nombre, kind, i, _match_end(lines, i))
            out.append(sym)
            if kind == "clase":
                clase_nombre, clase_fin = nombre, sym.end or 0
            continue
        if clase_fin and i <= clase_fin:
            mm = _JS_METHOD.match(ln)
            if mm and mm.group("n") not in ("if", "for", "while", "switch", "catch", "function", "return"):
                out.append(Symbol(f"{clase_nombre}.{mm.group('n')}", "método", i, _match_end(lines, i)))
    return out


def symbols_of(path: str, text: str) -> list[Symbol]:
    ext = "." + path.rsplit(".", 1)[-1].lower() if "." in path else ""
    if ext in PY_EXT:
        return _py_symbols(text)
    if ext in JS_EXT:
        return _js_symbols(text)
    raise ToolError(f"«{path}»: solo se entienden archivos Python (.py) y JS/TS (.js .jsx .ts .tsx). Usa read_file para otros.")


def _find_symbol(ctx: ToolContext, a: dict) -> str:
    nombre = str(a["name"]).strip()
    if not nombre:
        raise ToolError("«name» no puede estar vacío")
    ws, pat, exactos, parecidos = ctx.workspace, nombre.lower(), [], []
    for p in _iter_files(ws, a.get("path", "")):
        if p.suffix.lower() not in PY_EXT | JS_EXT or p.stat().st_size > MAX_FILE:
            continue
        rel = p.relative_to(ws.root).as_posix()
        try:
            syms = symbols_of(rel, p.read_text(encoding="utf-8", errors="replace"))
        except ToolError:
            continue                                         # un archivo que no se analiza no tapa el resto
        for s in syms:
            corto = s.name.rsplit(".", 1)[-1].lower()
            fila = f"{rel}:{s.start}  {s.kind} {s.name}"
            if s.name.lower() == pat or corto == pat:
                exactos.append(fila)
            elif pat in s.name.lower():
                parecidos.append(fila)
    todos = exactos + parecidos
    if not todos:
        return f"(sin coincidencias para «{nombre}»; prueba search_files con una parte del nombre)"
    salida = "\n".join(todos[:30])
    return salida + (f"\n… {len(todos) - 30} más: acota con path" if len(todos) > 30 else "") + \
        "\nLee uno con read_symbol(path, name)."


def _read_symbol(ctx: ToolContext, a: dict) -> str:
    ws, ruta, nombre = ctx.workspace, a["path"], str(a["name"]).strip()
    texto = ws.read(ruta)
    syms = symbols_of(ruta, texto)
    cand = [s for s in syms if s.name == nombre] or [s for s in syms if s.name.rsplit(".", 1)[-1] == nombre]
    if not cand:
        cercanos = [s.name for s in syms if nombre.lower() in s.name.lower()][:10] or [s.name for s in syms][:10]
        raise ToolError(f"no hay «{nombre}» en {ruta}. Símbolos disponibles: {', '.join(cercanos) or '(ninguno)'}")
    s = cand[0]
    lineas = texto.splitlines()
    fin = s.end or min(len(lineas), s.start + 59)
    aviso = "" if s.end else "\n… [no se pudo hallar el final con certeza: se muestran 60 líneas]"
    tope = min(fin, s.start + MAX_SYMBOL_LINES - 1)
    cuerpo = "\n".join(f"{i}\t{lineas[i - 1]}" for i in range(s.start, tope + 1))
    if tope < fin:
        aviso = f"\n… [{fin - tope} líneas más; usa read_file con offset={tope + 1}]"
    extra = f" (también en: {', '.join(c.name for c in cand[1:4])})" if len(cand) > 1 else ""
    return f"{ruta}: {s.kind} {s.name}, líneas {s.start}-{fin}{extra}\n{cuerpo}{aviso}"


def register_code_tools(reg: ToolRegistry) -> None:
    reg.register(Tool(
        "find_symbol",
        "Localiza dónde se define una función, clase o método en el código (Python, JS/TS) sin leer los archivos enteros. "
        "Úsala cuando sepas el nombre pero no el archivo (es el primer paso, el más barato); si no sabes el nombre, o es texto/configuración, usa search_files. Ej.: find_symbol name=\"calcular_iva\".",
        _obj({"name": _str("Nombre del símbolo (o parte)"), "path": _str("Carpeta donde buscar (vacío = todo el proyecto)")}, ["name"]),
        _find_symbol, read_only=True, category="code"))
    reg.register(Tool(
        "read_symbol",
        "Lee solo la definición de una función, clase o método de un archivo (con números de línea). Mejor que read_file cuando "
        "ya sabes el nombre. Para un método usa «Clase.metodo». Ej.: read_symbol path=\"app/fin.py\" name=\"Cliente.saludar\".",
        _obj({"path": _str("Ruta relativa al proyecto"), "name": _str("Nombre del símbolo")}, ["path", "name"]),
        _read_symbol, read_only=True, category="code"))
    maybe_register_index_tools(reg)                  # IX-02 (experimental, apagado de serie: ANDROMEDA_CODE_INDEX=1)


# ═════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════
# IX-02 / IX-04 (X1, 7-dic): herramientas de SOLO LECTURA sobre el índice estructural (app/code/index_store.py).
# EXPERIMENTAL: apagadas de serie; se registran solo con ANDROMEDA_CODE_INDEX=1 (reversión: quitar la variable / borrar el .db).
# ═════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════
import time as _time
from pathlib import Path

ORDEN_CONSULTA = (
    "Orden para localizar código (de barato a caro): 1) nombre exacto → buscar_simbolo (o find_symbol); 2) quién lo usa → llamadores / "
    "referencias; 3) estructura de un archivo → esquema_archivo; 4) texto libre o configuración (variables de entorno, claves) → "
    "search_files; 5) solo si no hay identificadores y la consulta es conceptual → search_docs (semántica, opcional). "
    "Lee con read_symbol antes que con read_file.")
_IDX: dict[str, tuple] = {}              # raíz → (CodeIndex, instante de la última actualización)
_REFRESH_S = 2.0


def _code_index(ctx: ToolContext):
    from app.code import index_store as ix
    root = str(ctx.workspace.root)
    hit = _IDX.get(root)
    if hit is None:
        db = (getattr(ctx, "extra", None) or {}).get("code_index_db")
        hit = (ix.CodeIndex(root, db), 0.0)
    idx, t = hit
    if _time.monotonic() - t > _REFRESH_S:                     # incremental por tamaño+mtime+hash: barato si nada cambió
        idx.update()
        t = _time.monotonic()
    _IDX[root] = (idx, t)
    return idx


def index_touch(root, paths: list[str]) -> dict | None:
    """W3/IX-04: hook de edición del modo Code. Tras write_file/edit_file/apply_patch/copy/move/delete llama a `CodeIndex.update([rutas])`
    (incremental, ~ms). Solo con ANDROMEDA_CODE_INDEX activo y solo si ya hay un índice abierto para esa raíz (la primera consulta lo
    construye: editar no dispara un barrido completo). Nunca propaga errores. Devuelve los contadores o None si no hizo nada."""
    from app.code import index_store as ix
    if not ix.enabled():
        return None
    try:
        rootp = Path(root).resolve()
        hit = _IDX.get(str(rootp))
        if hit is None:
            return None
        rel = []
        for p in paths:
            q = Path(str(p))
            q = q if q.is_absolute() else rootp / q
            try:
                rel.append(q.resolve().relative_to(rootp).as_posix())
            except ValueError:
                continue                                    # fuera del workspace: no se indexa
        if not rel:
            return None
        return hit[0].update(rel)
    except Exception:                                       # noqa: BLE001 — el índice es auxiliar: jamás rompe una edición
        return None


def _src_line(idx, path: str, line: int, cache: dict) -> str:
    if path not in cache:
        try:
            cache[path] = (idx.root / path).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            cache[path] = []
    ls = cache[path]
    return " ".join(ls[line - 1].split())[:110] if 1 <= line <= len(ls) else ""


def fmt_symbols(res: list[dict], limit: int = 15) -> str:
    out = [f"{r['path']}:{r['line']}-{r['end']}  {r['kind']} {r['qual']}  — {' '.join(r['sig'].split())[:90]}" for r in res[:limit]]
    if len(res) > limit:
        out.append(f"… {len(res) - limit} más: acota con path o kind")
    return "\n".join(out)


def fmt_refs(idx, res: list[dict], limit: int = 25) -> str:
    cache: dict = {}
    out = []
    for r in res[:limit]:
        en = f" en {r['in']}" if r["in"] else ""
        out.append(f"{r['path']}:{r['line']}{en} [{r['conf']}]  {_src_line(idx, r['path'], r['line'], cache)}")
    if len(res) > limit:
        out.append(f"… {len(res) - limit} más: acota con path")
    return "\n".join(out)


def _texto_exacto(idx, nombre: str) -> str:
    """W3: escalado estructural→texto cuando el índice no encuentra nada (la herramienta lo hace sola, sin otra ronda del modelo)."""
    hits = idx.grep_word(nombre)
    if not hits:
        return f"\n[escalado a texto] «{nombre}» tampoco aparece como texto exacto: prueba search_files con otras palabras."
    return "\n[escalado a texto] Coincidencias exactas por texto:\n" + "\n".join(f"{h['path']}:{h['line']}: {h['text']}" for h in hits)


def _buscar_simbolo(ctx: ToolContext, a: dict) -> str:
    nombre = str(a["name"]).strip()
    if not nombre:
        raise ToolError("«name» no puede estar vacío")
    res = _code_index(ctx).find_symbols(nombre, a.get("kind") or None, k=40, path=str(a.get("path") or ""))
    if not res:
        return (f"(sin símbolos para «{nombre}»). Si es texto, una variable de entorno o una clave de configuración, usa search_files; "
                "si solo conoces la idea, prueba con otra palabra del nombre.")
    txt = fmt_symbols(res) + "\nLee uno con read_symbol(path, name)."
    idx = _code_index(ctx)
    if idx.needs_text_escalation(res, nombre):                  # W3 (caso X08): ningún símbolo ES «nombre» → texto exacto
        hits = idx.grep_word(nombre)
        if hits:
            txt += (f"\n\n[escalado a texto] Ningún símbolo se llama exactamente «{nombre}» (solo lo contienen): puede ser una clave de "
                    "configuración o un campo. Coincidencias exactas por texto:\n"
                    + "\n".join(f"{h['path']}:{h['line']}: {h['text']}" for h in hits))
        else:
            txt += f"\n\n[escalado a texto] Ningún símbolo se llama exactamente «{nombre}» y el texto exacto tampoco aparece: prueba search_files con otras palabras."
    return txt


def _referencias(ctx: ToolContext, a: dict) -> str:
    idx = _code_index(ctx)
    res = idx.references(str(a["name"]).strip(), str(a.get("path") or ""))
    if not res:
        return (f"(sin referencias para «{a['name']}» en el índice)"
                + _texto_exacto(idx, str(a["name"]).strip().rsplit(".", 1)[-1]))
    return fmt_refs(idx, res) + "\n[confianza: extraida = lo dice el código; inferida = único candidato; ambigua = varios; sin_resolver = externo]"


def _llamadores(ctx: ToolContext, a: dict) -> str:
    idx = _code_index(ctx)
    res = idx.callers(str(a["name"]).strip())
    if not res:
        return (f"(nadie llama a «{a['name']}» según el índice; puede usarse por nombre/cadena)"
                + _texto_exacto(idx, str(a["name"]).strip().rsplit(".", 1)[-1]))
    return fmt_refs(idx, res) + "\n[confianza: extraida = lo dice el código; inferida = único candidato; ambigua = varios; sin_resolver = externo]"


def _esquema_archivo(ctx: ToolContext, a: dict) -> str:
    idx = _code_index(ctx)
    s = idx.file_schema(str(a["path"]).strip().lstrip("./"))
    if s is None:
        raise ToolError(f"«{a['path']}» no está en el índice (¿ruta relativa al proyecto? ¿archivo de otro lenguaje o excluido?)")
    if s["status"] != "ok":
        return f"{s['path']}: NO analizable/omitido ({s['status']}): {s['reason']}. Usa read_file."
    mods = sorted({i["module"] for i in s["imports"]})
    cab = f"{s['path']} ({s['lang']}, {s['nlines']} líneas)\nimporta: {', '.join(mods[:25]) or '(nada)'}"
    cuerpo = "\n".join(f"  {x['line']}-{x['end_line']}  {' '.join(x['sig'].split())[:100]}" for x in s["symbols"][:80])
    return cab + "\n" + cuerpo + (f"\n  … {len(s['symbols']) - 80} más" if len(s["symbols"]) > 80 else "")


def register_index_tools(reg: ToolRegistry) -> None:
    reg.register(Tool(
        "buscar_simbolo",
        "Localiza definiciones (clase, función, método, variable, interfaz) por NOMBRE en el índice del proyecto: devuelve ruta:línea-final, "
        "tipo y firma. Es la opción más barata cuando conoces el identificador. " + ORDEN_CONSULTA,
        _obj({"name": _str("Nombre (o parte) del símbolo"), "kind": _str("Opcional: class, function, method, variable…"),
              "path": _str("Opcional: carpeta o prefijo de ruta")}, ["name"]),
        _buscar_simbolo, read_only=True, category="code"))
    reg.register(Tool(
        "referencias",
        "Lista dónde se usa un nombre (llamadas y referencias) con ruta:línea, símbolo contenedor y confianza de la resolución. "
        "Ej.: referencias name=\"calcular_iva\".",
        _obj({"name": _str("Nombre del símbolo"), "path": _str("Opcional: carpeta o prefijo de ruta")}, ["name"]),
        _referencias, read_only=True, category="code"))
    reg.register(Tool(
        "llamadores",
        "Lista quién LLAMA a una función o método (ruta:línea, quién la llama y confianza). Ej.: llamadores name=\"Cliente.saludar\".",
        _obj({"name": _str("Nombre de la función o método")}, ["name"]),
        _llamadores, read_only=True, category="code"))
    reg.register(Tool(
        "esquema_archivo",
        "Esquema de UN archivo sin leerlo: importaciones y símbolos con su rango de líneas y firma. Mejor que read_file para orientarte.",
        _obj({"path": _str("Ruta relativa al proyecto")}, ["path"]),
        _esquema_archivo, read_only=True, category="code"))


def maybe_register_index_tools(reg: ToolRegistry) -> bool:
    """Registra las herramientas del índice solo si está activado (ANDROMEDA_CODE_INDEX=1). Devuelve si se registraron."""
    from app.code import index_store as ix
    if not ix.enabled():
        return False
    register_index_tools(reg)
    return True
