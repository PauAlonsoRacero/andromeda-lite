"""sheet_engine.py — ART2-011: motor de hojas v2. Analizador propio (sin `eval`, sin `ast` de Python) + evaluador sobre una lista cerrada de
funciones (`sheet_functions.FUNCS`).

· Fórmulas: números, «cadenas», TRUE/FALSE, A1, $A$1, rangos A1:B3 y columnas A:A, `Hoja2!A1`, `'Mi hoja'!A1:B3`, operadores + - * / ^ & % y
  comparaciones, funciones en inglés (o los alias en español de `docspec.schema.FORMULA_ES`) con «,» o «;».
· Contenido v1 `{"columns", "rows"}` = un libro de una hoja («Hoja1»); v2 `{"version": 2, "sheets": [...], "active": n}`.
· Ciclos: se detectan con un recorrido iterativo sobre las dependencias estáticas; las celdas del ciclo dan «#REF!» y el resto del libro se
  calcula. Sin recursión: una cadena de 500 fórmulas no agota la pila.
· Un error o una fórmula no analizable queda en SU celda («#ERR!», «#NAME?», …); nunca tumba el libro.
"""
from __future__ import annotations

import datetime as _dt
import re

from app.artifacts import sheet_functions as F
from app.artifacts.sheet_functions import FUNCS, Rng, XlErr, XlError
from app.environments.sheets_engine import VISUAL_OPS
from app.environments.sheets_engine import chart_data as _chart_data
from app.environments.sheets_engine import visual as _visual

MAX_COLS, MAX_ROWS, MAX_CELL, MAX_SHEETS = 26, 500, 2000, 12
MAX_ROW_REF = 1_048_576
MAX_TOKENS, MAX_DEPTH = 1200, 48
STEP_BUDGET = 25_000_000
DEFAULT_SHEET = "Hoja1"


class ParseError(Exception):
    def __init__(self, code: str, msg: str = ""):
        super().__init__(msg or code)
        self.code = code


# ───────────────────────────── analizador ─────────────────────────────
_TOK = re.compile(r"""
 (?P<ws>\s+)
|(?P<num>(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)
|(?P<str>"(?:[^"]|"")*")
|(?P<qsheet>'(?:[^']|'')+')(?=!)
|(?P<ref>\$?[A-Za-z]{1,3}\$?\d{1,7})(?![\w.$(])
|(?P<id>[^\W\d][\w.$]*)
|(?P<op><>|<=|>=|[-+*/^&=<>%(),;:!])
""", re.X)
_CELL = re.compile(r"^(\$?)([A-Za-z]{1,3})(\$?)(\d{1,7})$")
_COLID = re.compile(r"^(\$?)([A-Za-z])$")
_PLAIN_SHEET = re.compile(r"^[^\W\d][\w.]*$")


def _tokens(src: str) -> list[tuple[str, str]]:
    out, i, n = [], 0, len(src)
    while i < n:
        m = _TOK.match(src, i)
        if not m:
            raise ParseError("#ERR!", f"carácter no válido en «{src[i:i + 8]}»")
        i = m.end()
        k = m.lastgroup
        if k != "ws":
            out.append((k, m.group(k)))
            if len(out) > MAX_TOKENS:
                raise ParseError("#ERR!", "fórmula demasiado larga")
    return out


def _fname(raw: str) -> str:
    n = raw.upper()
    if n.startswith("_XLFN."):
        n = n[6:]
    if n not in FUNCS:
        try:
            from app.docspec.schema import FORMULA_ES
            n = FORMULA_ES.get(n, n)
        except Exception:                                   # pragma: no cover - docspec ausente
            pass
    return n


class _Parser:
    def __init__(self, toks):
        self.t, self.i, self.depth = toks, 0, 0

    def peek(self, k=0):
        j = self.i + k
        return self.t[j] if j < len(self.t) else ("end", "")

    def take(self):
        tok = self.peek()
        self.i += 1
        return tok

    def is_op(self, *ops, k=0):
        t = self.peek(k)
        return t[0] == "op" and t[1] in ops

    def expect(self, op):
        if not self.is_op(op):
            raise ParseError("#ERR!", f"se esperaba «{op}»")
        self.i += 1

    def parse(self):
        node = self.cmp()
        if self.peek()[0] != "end":
            raise ParseError("#ERR!", "sobra texto al final de la fórmula")
        return node

    def _bin(self, ops, nxt):
        a = nxt()
        while self.is_op(*ops):
            op = self.take()[1]
            a = ("bin", op, a, nxt())
        return a

    def cmp(self):
        return self._bin(("=", "<>", "<", ">", "<=", ">="), self.cat)

    def cat(self):
        return self._bin(("&",), self.add)

    def add(self):
        return self._bin(("+", "-"), self.mul)

    def mul(self):
        return self._bin(("*", "/"), self.pow)

    def pow(self):
        return self._bin(("^",), self.unary)

    def unary(self):
        if self.is_op("-", "+"):
            op = self.take()[1]
            self.depth += 1
            if self.depth > MAX_DEPTH:
                raise ParseError("#ERR!", "demasiado anidada")
            x = self.unary()
            self.depth -= 1
            return ("un", op, x)
        return self.postfix()

    def postfix(self):
        x = self.primary()
        while self.is_op("%"):
            self.take()
            x = ("pct", x)
        return x

    def _cell(self, tok):
        m = _CELL.match(tok)
        if not m or len(m.group(2)) != 1:
            raise ParseError("#NAME?", f"nombre no válido «{tok}»")
        c, r = ord(m.group(2).upper()) - 65, int(m.group(4))
        if not 1 <= r <= MAX_ROW_REF:
            raise ParseError("#REF!", "fila fuera de rango")
        return r - 1, c, bool(m.group(1)), bool(m.group(3))

    def _ref_after(self, sheet):
        k, v = self.peek()
        if k == "ref":
            self.take()
            r, c, ca, ra = self._cell(v)
            if self.is_op(":"):
                self.take()
                k2, v2 = self.take()
                if k2 != "ref":
                    raise ParseError("#ERR!", "rango incompleto")
                r2, c2, ca2, ra2 = self._cell(v2)
                return ("range", sheet, min(r, r2), min(c, c2), max(r, r2), max(c, c2), (ca, ra, ca2, ra2))
            return ("ref", sheet, r, c, (ca, ra))
        if k == "id" and _COLID.match(v) and self.is_op(":", k=1) and self.peek(2)[0] == "id" and _COLID.match(self.peek(2)[1]):
            a, b = _COLID.match(v), _COLID.match(self.peek(2)[1])
            self.i += 3
            ca, cb = ord(a.group(2).upper()) - 65, ord(b.group(2).upper()) - 65
            return ("range", sheet, 0, min(ca, cb), MAX_ROW_REF - 1, max(ca, cb), (bool(a.group(1)), False, bool(b.group(1)), False, "col"))
        raise ParseError("#REF!", "referencia no válida tras «!»")

    def primary(self):
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise ParseError("#ERR!", "demasiado anidada")
        try:
            k, v = self.take()
            if k == "num":
                f = float(v)
                if f != f or f in (float("inf"), float("-inf")):
                    raise ParseError("#NUM!", "número demasiado grande")
                return ("num", int(f) if f == int(f) and "." not in v and "e" not in v.lower() else f)
            if k == "str":
                return ("str", v[1:-1].replace('""', '"'))
            if k == "op" and v == "(":
                x = self.cmp()
                self.expect(")")
                return x
            if k == "qsheet":
                self.expect("!")
                return self._ref_after(v[1:-1].replace("''", "'"))
            if k == "ref":
                if self.is_op("!"):                              # hoja llamada «Q1»: parece una celda pero lleva «!»
                    self.take()
                    return self._ref_after(v)
                self.i -= 1
                return self._ref_after(None)
            if k == "id":
                if self.is_op("("):
                    self.take()
                    name = _fname(v)
                    if name not in FUNCS:
                        raise ParseError("#NAME?", f"función no disponible: {v.upper()}")
                    args = []
                    if not self.is_op(")"):
                        while True:
                            args.append(self.cmp())
                            if self.is_op(",", ";"):
                                self.take()
                                continue
                            break
                    self.expect(")")
                    _, _, mn, mx = FUNCS[name]
                    if not mn <= len(args) <= mx:
                        raise ParseError("#ERR!", f"{name}: número de argumentos no válido")
                    return ("call", name, args)
                if self.is_op("!"):
                    self.take()
                    return self._ref_after(v)
                if v.upper() in ("TRUE", "FALSE"):
                    return ("bool", v.upper() == "TRUE")
                if _COLID.match(v) and self.is_op(":"):
                    self.i -= 1
                    return self._ref_after(None)
                raise ParseError("#NAME?", f"nombre no reconocido «{v}»")
            raise ParseError("#ERR!", "expresión incompleta")
        finally:
            self.depth -= 1


_CACHE: dict[str, object] = {}


def parse(src: str):
    """«=…» → árbol, o ParseError(código). Con caché (las hojas repiten fórmulas)."""
    if not isinstance(src, str) or not src.startswith("=") or len(src) > MAX_CELL:
        raise ParseError("#ERR!", "no es una fórmula")
    hit = _CACHE.get(src)
    if hit is None:
        try:
            hit = _Parser(_tokens(src[1:])).parse()
        except ParseError as e:
            hit = e
        except RecursionError:
            hit = ParseError("#ERR!", "demasiado anidada")
        if len(_CACHE) > 4000:
            _CACHE.clear()
        _CACHE[src] = hit
    if isinstance(hit, ParseError):
        raise hit
    return hit


# ───────────────────────────── de árbol a texto ─────────────────────────────
_PREC = {"=": 1, "<>": 1, "<": 1, ">": 1, "<=": 1, ">=": 1, "&": 2, "+": 3, "-": 3, "*": 4, "/": 4, "^": 5}


def col_name(c: int) -> str:
    return chr(65 + c)


def quote_sheet(name: str) -> str:
    return name if _PLAIN_SHEET.match(name) and not _CELL.match(name) else "'" + name.replace("'", "''") + "'"


def _ref_txt(r, c, ca, ra):
    return f"{'$' if ca else ''}{col_name(c)}{'$' if ra else ''}{r + 1}"


def unparse(n, *, excel: bool = False, parent: int = 0) -> str:
    k = n[0]
    if k == "num":
        return repr(n[1])
    if k == "str":
        return '"' + n[1].replace('"', '""') + '"'
    if k == "bool":
        return "TRUE" if n[1] else "FALSE"
    pre = (quote_sheet(n[1]) + "!") if k in ("ref", "range") and n[1] is not None else ""
    if k == "ref":
        return pre + _ref_txt(n[2], n[3], *n[4])
    if k == "range":
        if len(n[6]) == 5:
            return f"{pre}{'$' if n[6][0] else ''}{col_name(n[3])}:{'$' if n[6][2] else ''}{col_name(n[5])}"
        return pre + _ref_txt(n[2], n[3], n[6][0], n[6][1]) + ":" + _ref_txt(n[4], n[5], n[6][2], n[6][3])
    if k == "pct":
        return unparse(n[1], excel=excel, parent=7) + "%"
    if k == "un":
        return n[1] + unparse(n[2], excel=excel, parent=6)
    if k == "bin":
        p = _PREC[n[1]]
        s = unparse(n[2], excel=excel, parent=p) + n[1] + unparse(n[3], excel=excel, parent=p + 1)
        return f"({s})" if p < parent else s
    if k == "call":
        name = ("_xlfn." + n[1]) if excel and n[1] in F.XLFN else n[1]
        return name + "(" + ",".join(unparse(a, excel=excel) for a in n[2]) + ")"
    raise ParseError("#ERR!")


def walk(n):
    yield n
    if n[0] in ("un", "pct"):
        yield from walk(n[-1] if n[0] == "pct" else n[2])
    elif n[0] == "bin":
        yield from walk(n[2])
        yield from walk(n[3])
    elif n[0] == "call":
        for a in n[2]:
            yield from walk(a)


def formula_supported(src: str, sheet_names=None) -> bool:
    """¿La fórmula usa SOLO lo que evalúa el motor (funciones de la lista cerrada, referencias de este libro)? Lo demás (WEBSERVICE, HYPERLINK,
    DDE «cmd|…», referencias a otro libro «[1]Hoja!A1», nombres) no se exporta ni se importa como fórmula viva."""
    try:
        tree = parse(src)
    except ParseError:
        return False
    if sheet_names is not None:
        known = {s.casefold() for s in sheet_names}
        for x in walk(tree):
            if x[0] in ("ref", "range") and x[1] is not None and x[1].casefold() not in known:
                return False
    return True


def canonical(src: str, *, excel: bool = False) -> str | None:
    """Fórmula normalizada («=…», funciones en inglés, «,» como separador) o None si no es soportada."""
    try:
        return "=" + unparse(parse(src), excel=excel)
    except ParseError:
        return None


def rename_sheet_in(src: str, old: str, new: str) -> str:
    """Reescribe las referencias `old!…` de una fórmula a `new!…` (cambiar el nombre de una pestaña no rompe las fórmulas)."""
    try:
        tree = parse(src)
    except ParseError:
        return src

    def rw(n):
        k = n[0]
        if k in ("ref", "range"):
            return (k, new) + n[2:] if n[1] is not None and n[1].casefold() == old.casefold() else n
        if k == "un":
            return ("un", n[1], rw(n[2]))
        if k == "pct":
            return ("pct", rw(n[1]))
        if k == "bin":
            return ("bin", n[1], rw(n[2]), rw(n[3]))
        if k == "call":
            return ("call", n[1], [rw(a) for a in n[2]])
        return n
    new_tree = rw(tree)
    return src if new_tree == tree else "=" + unparse(new_tree)


def shift_rows_in(src: str, sheet: str, at: int, *, own: bool) -> str:
    """Reescribe una fórmula tras INSERTAR una fila en la posición `at` (base 0) de `sheet`: lo que apuntaba de ahí hacia abajo baja una
    fila. `own` = la fórmula está en esa misma pestaña (sus referencias sin nombre también cuentan)."""
    try:
        tree = parse(src)
    except ParseError:
        return src

    def mia(nombre) -> bool:
        return own if nombre is None else nombre.casefold() == sheet.casefold()

    def rw(n):
        k = n[0]
        if k == "ref" and mia(n[1]) and n[2] >= at:
            return n[:2] + (n[2] + 1,) + n[3:]
        if k == "range" and mia(n[1]) and len(n[6]) == 4:
            return n[:2] + (n[2] + (n[2] >= at), n[3], n[4] + (n[4] >= at)) + n[5:]
        if k == "un":
            return ("un", n[1], rw(n[2]))
        if k == "pct":
            return ("pct", rw(n[1]))
        if k == "bin":
            return ("bin", n[1], rw(n[2]), rw(n[3]))
        if k == "call":
            return ("call", n[1], [rw(a) for a in n[2]])
        return n
    new_tree = rw(tree)
    return src if new_tree == tree else "=" + unparse(new_tree)


# ───────────────────────────── modelo del libro ─────────────────────────────
def is_v2(content) -> bool:
    return isinstance(content, dict) and "sheets" in content


def sheets_of(content: dict) -> list[dict]:
    """Lista de hojas de un contenido v1 o v2 (v1 = una hoja «Hoja1»)."""
    if is_v2(content):
        return content["sheets"]
    return [{"name": DEFAULT_SHEET, "columns": content["columns"], "rows": content["rows"]}]


def migrate_v1(content: dict) -> dict:
    """v1 → v2 sin pérdida (copia): una hoja «Hoja1» con las mismas filas. Idempotente sobre v2."""
    if is_v2(content):
        import copy
        return copy.deepcopy(content)
    import copy
    return {"version": 2, "sheets": [{"name": DEFAULT_SHEET, "columns": content["columns"], "rows": copy.deepcopy(content["rows"])}], "active": 0}


class Ctx:
    """Contexto de evaluación de UNA fórmula: lee celdas ya calculadas (orden topológico) y evalúa nodos."""

    def __init__(self, book: "Book"):
        self.b = book
        self.si = 0

    # ----- lectura
    def _sheet(self, name) -> int:
        if name is None:
            return self.si
        i = self.b.names.get(name.casefold())
        if i is None:
            raise XlError("#REF!")
        return i

    def arg(self, n):
        k = n[0]
        if k == "ref":
            return Rng([[self.b.cell(self._sheet(n[1]), n[2], n[3])]])
        if k == "range":
            return self.b.rng(self._sheet(n[1]), n[2], n[3], n[4], n[5])
        return self.ev(n)

    def ev(self, n):
        k = n[0]
        if k == "num" or k == "str" or k == "bool":
            return n[1]
        if k == "ref":
            return F.check(self.b.cell(self._sheet(n[1]), n[2], n[3]))
        if k == "range":
            raise XlError("#VALUE!")
        if k == "un":
            v = F.num(self.ev(n[2]))
            return -v if n[1] == "-" else v
        if k == "pct":
            return F.num(self.ev(n[1])) / 100
        if k == "bin":
            return self._bin(n)
        if k == "call":
            fn, lazy, _, _ = FUNCS[n[1]]
            self.b.steps += 1
            if lazy:
                return fn(self, n[2])
            return fn(*[self.arg(a) for a in n[2]])
        raise XlError("#ERR!")

    def _bin(self, n):
        op = n[1]
        a, b = self.ev(n[2]), self.ev(n[3])
        if op == "&":
            return F.cap(F.text(a) + F.text(b))
        if op in ("=", "<>", "<", ">", "<=", ">="):
            c = F.compare(a, b)
            return {"=": c == 0, "<>": c != 0, "<": c < 0, ">": c > 0, "<=": c <= 0, ">=": c >= 0}[op]
        x, y = F.num(a), F.num(b)
        try:
            if op == "+":
                return F.fin(x + y)
            if op == "-":
                return F.fin(x - y)
            if op == "*":
                return F.fin(x * y)
            if op == "/":
                if y == 0:
                    raise XlError("#DIV/0!")
                return F.fin(x / y)
            if x == 0 and y < 0:
                raise XlError("#DIV/0!")
            return F.fin(float(x) ** y)
        except OverflowError:
            raise XlError("#NUM!") from None


class Book:
    def __init__(self, content: dict, today: _dt.date | None = None):
        self.sheets = sheets_of(content)
        self.active = int(content.get("active", 0)) if is_v2(content) else 0
        self.names = {}
        for i, s in enumerate(self.sheets):
            self.names.setdefault(str(s["name"]).casefold(), i)
        self.steps = 0
        self.vals: dict[tuple[int, int, int], object] = {}
        self.forms: dict[tuple[int, int, int], object] = {}
        self.cycles: list[str] = []
        self._rcache: dict[tuple, Rng] = {}
        self.today = today
        self.ctx = Ctx(self)

    # ----- celdas
    def raw(self, si: int, r: int, c: int):
        rows = self.sheets[si]["rows"]
        return rows[r][c] if r < len(rows) and c < len(rows[r]) else None

    def cell(self, si: int, r: int, c: int):
        key = (si, r, c)
        if key in self.vals:
            return self.vals[key]
        if key in self.forms:                                  # no calculada aún (no debería ocurrir: el orden es topológico)
            raise XlError("#REF!")
        v = self.raw(si, r, c)
        if v is None or v == "":
            return None
        if isinstance(v, str) and v[:1] == "'" and v[1:2] in ("=", "+", "-", "@"):
            return v[1:]
        return v

    def rng(self, si: int, r1: int, c1: int, r2: int, c2: int) -> Rng:
        s = self.sheets[si]
        r2 = min(r2, max(len(s["rows"]), 1) - 1)
        c2 = min(c2, s["columns"] - 1)
        key = (si, r1, c1, r2, c2)
        hit = self._rcache.get(key)
        if hit is not None:
            return hit
        if r2 < r1 or c2 < c1:
            return Rng([[None]])
        self.steps += (r2 - r1 + 1) * (c2 - c1 + 1)
        if self.steps > STEP_BUDGET:
            raise XlError("#ERR!")
        out = Rng([[self.cell(si, r, c) for c in range(c1, c2 + 1)] for r in range(r1, r2 + 1)])
        if len(self._rcache) < 4000:
            self._rcache[key] = out
        return out

    # ----- cálculo
    def _deps(self, si: int, node, fcells: dict[int, list]) -> list[tuple[int, int, int]]:
        out = []
        for x in walk(node):
            if x[0] == "ref":
                j = self.names.get(x[1].casefold()) if x[1] is not None else si
                if j is not None and (j, x[2], x[3]) in self.forms:
                    out.append((j, x[2], x[3]))
            elif x[0] == "range":
                j = self.names.get(x[1].casefold()) if x[1] is not None else si
                if j is None:
                    continue
                r1, c1, r2, c2 = x[2], x[3], x[4], x[5]
                area = (r2 - r1 + 1) * (c2 - c1 + 1)
                cells = fcells.get(j, [])
                if area <= len(cells):
                    out += [(j, r, c) for r in range(r1, min(r2, len(self.sheets[j]["rows"]) - 1) + 1) for c in range(c1, c2 + 1) if (j, r, c) in self.forms]
                else:
                    out += [k for k in cells if r1 <= k[1] <= r2 and c1 <= k[2] <= c2]
        return out

    def compute(self) -> "Book":
        fcells: dict[int, list] = {}
        for si, s in enumerate(self.sheets):
            for r, row in enumerate(s["rows"]):
                for c, v in enumerate(row):
                    if isinstance(v, str) and v.startswith("="):
                        key = (si, r, c)
                        try:
                            self.forms[key] = parse(v)
                        except ParseError as e:
                            self.forms[key] = e
                        fcells.setdefault(si, []).append(key)
        state: dict[tuple, int] = {}
        order: list[tuple] = []
        cyc: set[tuple] = set()
        for start in self.forms:
            if start in state:
                continue
            state[start] = 1
            path = [start]
            stack = [(start, iter(self._deps_of(start, fcells)))]
            while stack:
                key, it = stack[-1]
                nxt = next(it, None)
                if nxt is None:
                    stack.pop()
                    path.pop()
                    state[key] = 2
                    order.append(key)
                    continue
                st = state.get(nxt, 0)
                if st == 1:
                    cyc.update(path[path.index(nxt):])
                elif st == 0:
                    state[nxt] = 1
                    path.append(nxt)
                    stack.append((nxt, iter(self._deps_of(nxt, fcells))))
        for key in order:
            node = self.forms[key]
            if key in cyc:
                self.vals[key] = XlErr("#REF!")
                continue
            if isinstance(node, ParseError):
                self.vals[key] = XlErr(node.code)
                continue
            self.ctx.si = key[0]
            try:
                v = self.ctx.arg(node)
                if isinstance(v, Rng):
                    v = F.sc(v)
                self.vals[key] = 0 if v is None else v
            except XlError as e:
                self.vals[key] = XlErr(e.code)
            except (RecursionError, OverflowError, ZeroDivisionError, ValueError):
                self.vals[key] = XlErr("#ERR!")
        self.cycles = sorted(f"{self.sheets[k[0]]['name']}!{col_name(k[2])}{k[1] + 1}" for k in cyc)
        return self

    def _deps_of(self, key, fcells):
        node = self.forms[key]
        return [] if isinstance(node, ParseError) else self._deps(key[0], node, fcells)

    # ----- salida
    def values(self, si: int) -> list[list]:
        s = self.sheets[si]
        types = [(x or {}).get("type") if isinstance(x, dict) else None for x in (s.get("cols") or [])]
        out = []
        for r, row in enumerate(s["rows"]):
            fila = []
            for c in range(len(row)):
                v = self.cell(si, r, c)
                if v is None and (si, r, c) not in self.forms and self.raw(si, r, c) == "":
                    v = ""                                      # el texto vacío se conserva (v1 devolvía «» tal cual)
                if isinstance(v, XlErr):
                    v = v.code
                elif isinstance(v, float):
                    v = round(v, 10)
                    if v == int(v) and abs(v) < 1e15:
                        v = int(v)
                if c < len(types) and types[c] == "date" and F.is_num(v) and 1 <= v <= 2958465 and (si, r, c) in self.forms:
                    v = F.serial_to_date(v).isoformat()
                fila.append(v)
            out.append(fila)
        return out


def evaluate_book(content: dict, today: _dt.date | None = None) -> dict:
    """{"sheets": [{"name", "values", "format"}], "active", "cycles"}: lo que pinta la interfaz."""
    b = Book(content, today).compute()
    sheets = []
    for i, s in enumerate(b.sheets):
        vals = b.values(i)
        sheets.append({"name": s["name"], "values": vals, "format": conditional_format(s, vals)})
        if s.get("charts"):
            sheets[-1]["charts"] = [_chart_data(g, vals) for g in s["charts"]]
    return {"sheets": sheets, "active": b.active if 0 <= b.active < len(sheets) else 0, "cycles": b.cycles}


def evaluate(content: dict) -> list[list]:
    """Valores calculados de la hoja activa (misma forma que `rows`). Compatibilidad con v1."""
    r = evaluate_book(content)
    return r["sheets"][r["active"]]["values"]


# ───────────────────────────── formato condicional declarativo ─────────────────────────────
CF_OPS = ("gt", "ge", "lt", "le", "eq", "ne", "between", "contains", "begins", "ends", "empty", "not_empty", "error", *VISUAL_OPS)
CF_COLORS = {"red": "#f8d7da", "green": "#d4edda", "yellow": "#fff3cd", "blue": "#d6e9ff", "orange": "#ffe5cc", "gray": "#e2e3e5", "purple": "#e6d9f5"}
CF_FONT = {"red": "#842029", "green": "#0f5132", "yellow": "#664d03", "blue": "#084298", "orange": "#7a3e00", "gray": "#41464b", "purple": "#432874"}
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
MAX_CF = 50


def cf_color(v, font: bool = False) -> str:
    if isinstance(v, str) and v in CF_COLORS:
        return (CF_FONT if font else CF_COLORS)[v]
    if isinstance(v, str) and _HEX.match(v):
        return v.lower()
    raise ValueError(f"color no válido «{v}» (usa #rrggbb o {', '.join(CF_COLORS)})")


def parse_range(rng: str) -> tuple[int, int, int, int]:
    """«B2:B10», «B2», «B:B» → (fila1, col1, fila2, col2) base 0."""
    m = re.fullmatch(r"\$?([A-Za-z])\$?(\d{1,4})(?::\$?([A-Za-z])\$?(\d{1,4}))?", str(rng).strip())
    if m:
        c1, r1 = ord(m.group(1).upper()) - 65, int(m.group(2)) - 1
        c2, r2 = (ord(m.group(3).upper()) - 65, int(m.group(4)) - 1) if m.group(3) else (c1, r1)
    else:
        m = re.fullmatch(r"([A-Za-z]):([A-Za-z])", str(rng).strip())
        if not m:
            raise ValueError(f"rango no válido «{rng}» (usa A1:B9 o A:A)")
        c1, c2, r1, r2 = ord(m.group(1).upper()) - 65, ord(m.group(2).upper()) - 65, 0, MAX_ROWS - 1
    if not (0 <= c1 < MAX_COLS and 0 <= c2 < MAX_COLS and 0 <= r1 < MAX_ROWS and 0 <= r2 < MAX_ROWS):
        raise ValueError(f"rango «{rng}» fuera de la hoja (A–Z, 1–{MAX_ROWS})")
    return min(r1, r2), min(c1, c2), max(r1, r2), max(c1, c2)


def validate_cf(rules) -> list[dict]:
    """Reglas declarativas. Se rechaza lo que no se reconoce; nada se evalúa como código."""
    if not isinstance(rules, list) or len(rules) > MAX_CF:
        raise ValueError(f"«cf» debe ser una lista de como mucho {MAX_CF} reglas")
    out = []
    for i, r in enumerate(rules):
        w = f"cf[{i}]"
        if not isinstance(r, dict) or set(r) - {"range", "op", "value", "value2", "style"}:
            raise ValueError(f"{w}: campos permitidos: range, op, value, value2, style")
        parse_range(r.get("range"))
        op = r.get("op")
        if op not in CF_OPS:
            raise ValueError(f"{w}.op: uno de {', '.join(CF_OPS)}")
        for k in ("value", "value2"):
            v = r.get(k)
            if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float, str)) or (isinstance(v, str) and len(v) > 200)):
                raise ValueError(f"{w}.{k}: número o texto corto")
        if op in ("gt", "ge", "lt", "le", "eq", "ne", "contains", "begins", "ends", "between") and r.get("value") is None:
            raise ValueError(f"{w}: «{op}» necesita «value»")
        if op == "between" and r.get("value2") is None:
            raise ValueError(f"{w}: «between» necesita «value2»")
        st = r.get("style")
        if op in VISUAL_OPS:                                              # escala, barra e iconos: el color es opcional y no hay condición
            if r.get("value") is not None or r.get("value2") is not None or (st and (not isinstance(st, dict) or set(st) != {"bg"})):
                raise ValueError(f"{w}: «{op}» solo lleva range y, si acaso, style.bg")
            out.append({"range": r["range"], "op": op} | ({"style": {"bg": cf_color(st["bg"])}} if st else {}))
            continue
        if not isinstance(st, dict) or not st or set(st) - {"bg", "color", "bold"}:
            raise ValueError(f"{w}.style: objeto con bg, color y/o bold")
        clean = {}
        if "bg" in st:
            clean["bg"] = cf_color(st["bg"])
        if "color" in st:
            clean["color"] = cf_color(st["color"], font=True)
        if "bold" in st:
            if not isinstance(st["bold"], bool):
                raise ValueError(f"{w}.style.bold: verdadero o falso")
            clean["bold"] = st["bold"]
        out.append({k: r[k] for k in ("range", "op", "value", "value2") if r.get(k) is not None} | {"style": clean})
    return out


def _cf_hit(op, value, value2, v) -> bool:
    err = isinstance(v, str) and v in F.ERRORS
    if op == "error":
        return err
    if op == "empty":
        return v is None or v == ""
    if op == "not_empty":
        return not (v is None or v == "")
    if v is None or v == "" or err:
        return False
    if op in ("contains", "begins", "ends"):
        s, t = F.text(v).casefold(), str(value).casefold()
        return t in s if op == "contains" else s.startswith(t) if op == "begins" else s.endswith(t)
    a, b = v, value
    if F.is_num(a) != F.is_num(b):
        try:
            a, b = (a, float(b)) if F.is_num(a) else (float(a), b)
        except (TypeError, ValueError):
            return op == "ne"
    if op == "between":
        try:
            return float(min(value, value2)) <= float(v) <= float(max(value, value2))
        except (TypeError, ValueError):
            return False
    c = F.compare(a, b)
    return {"gt": c > 0, "ge": c >= 0, "lt": c < 0, "le": c <= 0, "eq": c == 0, "ne": c != 0}[op]


def resolve_style(st: dict) -> dict:
    """Estilo con los nombres de color resueltos a #rrggbb (la interfaz y el XLSX solo reciben hex validado)."""
    out = {}
    if "bg" in st:
        out["bg"] = cf_color(st["bg"])
    if "color" in st:
        out["color"] = cf_color(st["color"], font=True)
    if "bold" in st:
        out["bold"] = bool(st["bold"])
    return out


def conditional_format(sheet: dict, values: list[list]) -> dict:
    """{«B3»: {bg, color, bold}} para las celdas que cumplen alguna regla (gana la primera). Estilos ya validados."""
    out: dict[str, dict] = {}
    for rule in sheet.get("cf") or []:
        try:
            r1, c1, r2, c2 = parse_range(rule["range"])
        except (ValueError, KeyError):
            continue
        if rule["op"] in VISUAL_OPS:
            celdas = [(f"{col_name(c)}{r + 1}", values[r][c]) for r in range(r1, min(r2, len(values) - 1) + 1) for c in range(c1, min(c2, len(values[r]) - 1) + 1)]
            for ref, st in _visual(rule, celdas).items():
                out[ref] = {**st, **out.get(ref, {})}
            continue
        for r in range(r1, min(r2, len(values) - 1) + 1):
            row = values[r]
            for c in range(c1, min(c2, len(row) - 1) + 1):
                ref = f"{col_name(c)}{r + 1}"
                if not (out.get(ref) or {}).keys() & {"bg", "color", "bold"} and _cf_hit(rule["op"], rule.get("value"), rule.get("value2"), row[c]):
                    out[ref] = {**out.get(ref, {}), **resolve_style(rule["style"])}
    return out
