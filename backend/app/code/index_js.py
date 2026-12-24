"""index_js.py — extractor determinista por expresiones regulares para JS/TS/JSX/TSX (IX-02).

APROXIMACIÓN declarada: sin tree-sitter (no instalado ni declarado; sin dependencias nuevas). Se «sanea» el texto (comentarios, cadenas,
plantillas y regex quedan en blanco conservando saltos de línea) y sobre eso se buscan definiciones, importaciones y llamadas; el final
de cada símbolo sale del emparejado de llaves. Limitaciones: no entiende decoradores/overloads, expresiones dentro de `${}` de plantillas
(se ignoran), ni JSX con apóstrofos en el texto (una cadena sin cerrar termina al final de línea). Un archivo con llaves desbalanceadas
o minificado se registra como NO analizable. Misma interfaz que index_py.parse → se puede sustituir por tree-sitter.
"""
from __future__ import annotations

import re

from app.code.index_store import Imp, Parsed, Ref, Sym

_KW = frozenset("""if for while switch catch function return typeof instanceof new delete void await yield else do try finally throw
case default break continue class extends super this import export from as of in var let const async static get set with debugger
require interface type enum namespace declare abstract implements readonly public private protected constructor""".split())
_REGEX_PREV = set("(,=:[!&|?{};+-*%<>~^")


def sanitize(src: str) -> str:
    """Mismo largo y mismas líneas; comentarios/cadenas/plantillas/regex → espacios."""
    out = list(src)
    n, i = len(src), 0
    prev = ""                                   # último carácter significativo
    while i < n:
        c, nx = src[i], src[i:i + 2]
        if nx == "//":
            j = src.find("\n", i)
            j = n if j < 0 else j
            for k in range(i, j):
                out[k] = " "
            i = j
        elif nx == "/*":
            j = src.find("*/", i + 2)
            j = n if j < 0 else j + 2
            for k in range(i, j):
                if src[k] != "\n":
                    out[k] = " "
            i = j
        elif c in "'\"":
            j = i + 1
            while j < n and src[j] != c and src[j] != "\n":
                j += 2 if src[j] == "\\" else 1
            j = min(j + 1, n) if j < n and src[j] == c else j
            for k in range(i + 1, max(i + 1, j - 1)):
                out[k] = " "
            prev = c
            i = j
        elif c == "`":
            j = i + 1
            while j < n and src[j] != "`":
                j += 2 if src[j] == "\\" else 1
            j = min(j + 1, n)
            for k in range(i + 1, max(i + 1, j - 1)):
                if src[k] != "\n":
                    out[k] = " "
            prev = c
            i = j
        elif c == "/" and (prev == "" or prev in _REGEX_PREV):
            j, clase = i + 1, False
            while j < n and src[j] != "\n":
                if src[j] == "\\":
                    j += 2
                    continue
                if src[j] == "[":
                    clase = True
                elif src[j] == "]":
                    clase = False
                elif src[j] == "/" and not clase:
                    break
                j += 1
            if j < n and src[j] == "/":
                for k in range(i + 1, j):
                    out[k] = " "
                prev = "/"
                i = j + 1
            else:
                prev = c
                i += 1
        else:
            if not c.isspace():
                prev = c
            i += 1
    return "".join(out)


_DEF = re.compile(
    r"^[ \t]*(?:export\s+(?:default\s+)?)?(?:declare\s+)?(?:abstract\s+)?"
    r"(?:(?P<kf>async\s+function\s*\*?|function\s*\*?)\s*(?P<nf>[\w$]+)"
    r"|(?P<kc>class)\s+(?P<nc>[\w$]+)"
    r"|(?P<ki>interface)\s+(?P<ni>[\w$]+)"
    r"|(?P<kt>type)\s+(?P<nt>[\w$]+)\s*(?:<[^=]*>)?\s*="
    r"|(?P<ke>(?:const\s+)?enum)\s+(?P<ne>[\w$]+)"
    r"|(?:const|let|var)\s+(?P<nv>[\w$]+)\s*(?::[^=]+)?=\s*(?P<rhs>.*))", re.M)
_ARROW = re.compile(r"^(?:async\s+)?(?:\([^)]*\)|[\w$]+)\s*(?::[^=]+)?=>|^(?:async\s+)?function\b")
_METHOD = re.compile(r"^[ \t]+(?:(?:static|async|get|set|public|private|protected|readonly|override)\s+)*(?P<n>[\w$]+)\s*(?:<[^>]*>)?\s*\([^;{}]*\)\s*(?::\s*[^{;=]+)?\{",
                     re.M)
_IMP_FROM = re.compile(r"^[ \t]*import\s+(?:type\s+)?(?P<what>[^;'\"]*?)\s*from\s*['\"](?P<m>[^'\"]+)['\"]", re.M)
_IMP_BARE = re.compile(r"^[ \t]*import\s*['\"](?P<m>[^'\"]+)['\"]", re.M)
_REQ = re.compile(r"(?:const|let|var)\s+(?P<what>[\w$]+|\{[^}]*\})\s*=\s*require\(\s*['\"](?P<m>[^'\"]+)['\"]\s*\)")
_CALL = re.compile(r"(?<![\w$])(?P<recv>(?:[\w$]+(?:\??\.)|this\.)*)(?P<n>[\w$]+)\s*(?:<[^<>()]*>)?\(")
_NEW = re.compile(r"\bnew\s+(?P<n>[\w$]+)")
_IDENT = re.compile(r"[\w$]+")


def _end(clean: str, starts: list[int], line: int) -> int:
    """Línea (1-based) donde cierra la primera llave abierta desde `line`; sin llaves: la misma línea (o hasta `;`)."""
    i = starts[line - 1]
    n = len(clean)
    depth, abierta = 0, False
    lim = min(n, i + 400_000)
    j = i
    while j < lim:
        ch = clean[j]
        if ch == "{":
            depth, abierta = depth + 1, True
        elif ch == "}":
            depth -= 1
            if abierta and depth <= 0:
                return clean.count("\n", 0, j) + 1
        elif ch == ";" and not abierta:
            return clean.count("\n", 0, j) + 1
        elif ch == "\n" and not abierta:
            # sin llave en la primera línea: puede ser `=> {` en la siguiente o una expresión; se mira la línea siguiente
            if clean[i:j].rstrip().endswith(("=>", "=", "(", ",")):
                pass
            else:
                return clean.count("\n", 0, j) + 1
        j += 1
    return line


def _balanced(clean: str) -> bool:
    d = {"{": 0, "(": 0, "[": 0}
    par = {"}": "{", ")": "(", "]": "["}
    for ch in clean:
        if ch in d:
            d[ch] += 1
        elif ch in par:
            d[par[ch]] -= 1
            if d[par[ch]] < 0:
                return False
    return all(v == 0 for v in d.values())


def parse(text: str, path: str = "") -> Parsed:
    lang = "typescript" if path.lower().endswith((".ts", ".tsx")) else "javascript"
    if not text.strip():
        return Parsed(lang, [], [], [], None)
    lineas_raw = text.split("\n")
    if len(lineas_raw) <= 5 and max(map(len, lineas_raw)) > 2000 or max(map(len, lineas_raw)) > 20_000:
        return Parsed(lang, [], [], [], "minificado o línea demasiado larga (>2000 con ≤5 líneas)")
    clean = sanitize(text)
    if not _balanced(clean):
        return Parsed(lang, [], [], [], "llaves/paréntesis desbalanceados (JSX con texto raro, sintaxis no soportada o código roto)")
    starts, pos = [], 0
    for ln in clean.split("\n"):
        starts.append(pos)
        pos += len(ln) + 1
    raw = text.split("\n")

    def line_of(off: int) -> int:
        return clean.count("\n", 0, off) + 1

    syms: list[Sym] = []
    imps: list[Imp] = []
    refs: list[Ref] = []
    defline: set[tuple[int, str]] = set()          # (línea, nombre) de definiciones: no son llamadas
    for m in _DEF.finditer(clean):
        ln = line_of(m.start())
        if m.group("nf"):
            nombre, kind = m.group("nf"), "function"
        elif m.group("nc"):
            nombre, kind = m.group("nc"), "class"
        elif m.group("ni"):
            nombre, kind = m.group("ni"), "interface"
        elif m.group("nt"):
            nombre, kind = m.group("nt"), "type"
        elif m.group("ne"):
            nombre, kind = m.group("ne"), "enum"
        else:
            rhs = (m.group("rhs") or "").strip()
            nombre = m.group("nv")
            kind = "function" if _ARROW.match(rhs) else "variable"
        indent = len(m.group(0)) - len(m.group(0).lstrip())
        if indent > 4 and kind in ("variable",):       # variables locales de funciones: ruido
            continue
        fin = _end(clean, starts, ln) if kind != "variable" else _end(clean, starts, ln)
        syms.append(Sym(nombre, nombre, kind, ln, max(fin, ln), raw[ln - 1].strip()[:160], ""))
        defline.add((ln, nombre))
    # métodos dentro de clases
    for c in [s for s in syms if s.kind in ("class",)]:
        seg_ini = starts[c.line - 1]
        seg_fin = starts[min(c.end, len(starts)) - 1] + len(clean.split("\n", c.end)[c.end - 1]) if c.end <= len(starts) else len(clean)
        for m in _METHOD.finditer(clean, seg_ini, seg_fin):
            n = m.group("n")
            if n in _KW:
                continue
            ln = line_of(m.start())
            if ln == c.line:
                continue
            syms.append(Sym(n, f"{c.name}.{n}", "method", ln, max(_end(clean, starts, ln), ln), raw[ln - 1].strip()[:160], c.name))
            defline.add((ln, n))
    # importaciones
    for m in _IMP_FROM.finditer(clean):
        ln = line_of(m.start())
        mod, what = m.group("m"), m.group("what").strip()
        # el texto saneado vacía las cadenas: el módulo se lee del original en esa línea
        mod = _orig_module(raw, ln) or mod
        _imp_what(imps, ln, mod, what)
    for m in _IMP_BARE.finditer(clean):
        ln = line_of(m.start())
        imps.append(Imp(ln, _orig_module(raw, ln) or m.group("m"), "", ""))
    for m in _REQ.finditer(clean):
        ln = line_of(m.start())
        mod = _orig_module(raw, ln, req=True) or m.group("m")
        what = m.group("what")
        if what.startswith("{"):
            for part in what.strip("{} ").split(","):
                p = part.strip()
                if p:
                    a, _, b = p.partition(":")
                    imps.append(Imp(ln, mod, a.strip(), b.strip()))
        else:
            imps.append(Imp(ln, mod, "*", what))
    conocidos = {s.name for s in syms} | {i.alias or i.name for i in imps if i.name not in ("", "*")} | {i.alias for i in imps if i.name == "*"}
    # encl por línea: símbolo más interno que contiene la línea
    cont = sorted([s for s in syms if s.kind in ("function", "method", "class")], key=lambda s: (s.line, -s.end))

    def encl_of(ln: int) -> str:
        best = ""
        for s in cont:
            if s.line > ln:
                break
            if s.line <= ln <= s.end:
                best = s.qual
        return best
    vistos: set[tuple[int, str, str]] = set()
    for m in _CALL.finditer(clean):
        n = m.group("n")
        if n in _KW:
            continue
        ln = line_of(m.start("n"))
        if (ln, n) in defline:
            continue
        recv = m.group("recv").rstrip(".").replace("?.", ".")
        k = (ln, n, recv)
        if k in vistos:
            continue
        vistos.add(k)
        refs.append(Ref(n, ln, "call", encl_of(ln), recv))
    for m in _NEW.finditer(clean):
        n = m.group("n")
        ln = line_of(m.start("n"))
        if (ln, n, "") not in vistos:
            vistos.add((ln, n, ""))
            refs.append(Ref(n, ln, "call", encl_of(ln), ""))
    # referencias por nombre a cosas del propio archivo / importadas (no llamadas): JSX <Comp/>, pasar callbacks, instanceof…
    for m in _IDENT.finditer(clean):
        n = m.group(0)
        if n not in conocidos or n in _KW:
            continue
        ln = line_of(m.start())
        if (ln, n) in defline or any(k[0] == ln and k[1] == n for k in ()):
            continue
        if (ln, n, "") in vistos or any((ln, n, r) in vistos for r in ("",)):
            continue
        if m.start() > 0 and clean[m.start() - 1] == ".":
            continue
        if any(i.line == ln and (i.alias or i.name) == n for i in imps):
            continue
        vistos.add((ln, n, ""))
        refs.append(Ref(n, ln, "ref", encl_of(ln), ""))
    return Parsed(lang, syms, refs, imps, None)


def _orig_module(raw: list[str], ln: int, req: bool = False) -> str:
    for k in range(ln - 1, min(len(raw), ln + 12)):
        mm = re.search(r"""(?:from\s*|require\(\s*|import\s*)['"]([^'"]+)['"]""", raw[k])
        if mm:
            return mm.group(1)
    return ""


def _imp_what(imps: list[Imp], ln: int, mod: str, what: str) -> None:
    what = what.strip()
    if not what:
        return
    default, brace = what, ""
    if "{" in what:
        default, _, rest = what.partition("{")
        brace = rest.rsplit("}", 1)[0]
        default = default.strip().rstrip(",").strip()
    if default.startswith("*"):
        imps.append(Imp(ln, mod, "*", default.split(" as ")[-1].strip()))
        default = ""
    if default:
        imps.append(Imp(ln, mod, "default", default))
    for part in brace.split(","):
        p = part.strip()
        if not p:
            continue
        p = re.sub(r"^type\s+", "", p)
        a, _, b = p.partition(" as ")
        imps.append(Imp(ln, mod, a.strip(), b.strip()))
