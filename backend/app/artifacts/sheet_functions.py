"""sheet_functions.py — ART2-011: lista CERRADA de funciones de la hoja (sin eval, sin acceso a nada fuera de los valores recibidos).

Tipos de valor: None (vacío), int/float, str, bool, `XlErr` (error almacenado en una celda) y `Rng` (rango 2D, solo como argumento).
Un error de cálculo se señala con `XlError(código)`. Las funciones «perezosas» (IF, IFERROR, IFS, ISERROR) reciben los nodos sin evaluar.
Cada función se registra en FUNCS con (función, perezosa, mín. args, máx. args).
"""
from __future__ import annotations

import datetime as _dt
import math
import re
from decimal import ROUND_DOWN, ROUND_HALF_UP, ROUND_UP, Decimal, InvalidOperation

MAX_STR = 32_768
ERRORS = ("#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#ERR!", "#N/A", "#NUM!")


class XlError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class XlErr:
    """Error guardado como valor de una celda calculada."""
    __slots__ = ("code",)

    def __init__(self, code: str):
        self.code = code

    def __repr__(self) -> str:                               # pragma: no cover
        return f"XlErr({self.code})"


class Rng:
    __slots__ = ("rows",)

    def __init__(self, rows: list[list]):
        self.rows = rows

    def flat(self):
        for r in self.rows:
            yield from r

    @property
    def h(self) -> int:
        return len(self.rows)

    @property
    def w(self) -> int:
        return len(self.rows[0]) if self.rows else 0


_NUM = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")
_ISO = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_EPOCH = _dt.date(1899, 12, 30)


def is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def date_to_serial(d: _dt.date) -> int:
    return (d - _EPOCH).days


def serial_to_date(n) -> _dt.date:
    try:
        return _EPOCH + _dt.timedelta(days=int(math.floor(n)))
    except (OverflowError, ValueError):
        raise XlError("#NUM!") from None


def iso_to_serial(s: str):
    m = _ISO.match(s.strip())
    if not m:
        return None
    try:
        return date_to_serial(_dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))))
    except ValueError:
        return None


def check(v):
    if isinstance(v, XlErr):
        raise XlError(v.code)
    return v


def sc(v):
    """Desenvuelve un rango 1×1 (referencia a una celda) a su valor; un rango mayor no es un escalar."""
    if isinstance(v, Rng):
        if v.h == 1 and v.w == 1:
            v = v.rows[0][0]
        else:
            raise XlError("#VALUE!")
    return check(v)


def num(v):
    v = sc(v)
    if v is None or v == "":
        return 0
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (int, float)):
        if isinstance(v, float) and not math.isfinite(v):
            raise XlError("#NUM!")
        return v
    s = str(v).strip()
    if _NUM.match(s):
        return float(s) if ("." in s or "e" in s.lower()) else int(s)
    if s.endswith("%") and _NUM.match(s[:-1].strip()):
        return float(s[:-1]) / 100
    d = iso_to_serial(s)
    if d is not None:
        return d
    raise XlError("#VALUE!")


def fin(x):
    """Resultado numérico: sin inf/NaN ni complejos."""
    if isinstance(x, complex):
        raise XlError("#NUM!")
    if isinstance(x, float) and not math.isfinite(x):
        raise XlError("#NUM!")
    return x


def text(v) -> str:
    v = sc(v)
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, float):
        if v == int(v) and abs(v) < 1e15:
            return str(int(v))
        return f"{v:.15g}"
    s = str(v)
    return s


def cap(s: str) -> str:
    if len(s) > MAX_STR:
        raise XlError("#VALUE!")
    return s


def truthy(v) -> bool:
    v = sc(v)
    if v is None or v == "":
        return False
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v != 0
    s = str(v).strip().upper()
    if s == "TRUE":
        return True
    if s == "FALSE":
        return False
    raise XlError("#VALUE!")


def _rank(v) -> int:
    return 0 if is_num(v) else 2 if isinstance(v, bool) else 1


def compare(a, b) -> int:
    """Orden de Excel: números < texto < lógicos; el texto sin distinguir mayúsculas; vacío como 0 / «» / FALSE según el otro."""
    if a is None:
        a = "" if isinstance(b, str) else False if isinstance(b, bool) else 0
    if b is None:
        b = "" if isinstance(a, str) else False if isinstance(a, bool) else 0
    ra, rb = _rank(a), _rank(b)
    if ra != rb:
        return -1 if ra < rb else 1
    if ra == 1:
        a, b = str(a).casefold(), str(b).casefold()
    return (a > b) - (a < b)


def _wild(pat: str):
    out, i = [], 0
    while i < len(pat):
        ch = pat[i]
        if ch == "~" and i + 1 < len(pat):
            out.append(re.escape(pat[i + 1]))
            i += 2
            continue
        out.append(".*" if ch == "*" else "." if ch == "?" else re.escape(ch))
        i += 1
    return re.compile("".join(out), re.S | re.I)


def _has_wild(s: str) -> bool:
    return "*" in s or "?" in s


def _operand(s: str):
    s2 = s.strip()
    if _NUM.match(s2):
        return float(s2) if ("." in s2 or "e" in s2.lower()) else int(s2)
    d = iso_to_serial(s2)
    return d if d is not None else s


def make_crit(c):
    """Criterio de SUMIF/COUNTIF: número, texto con comodines o «>5», «<=10», «<>x», «=abc»."""
    c = sc(c)
    op, operand = "=", c
    if isinstance(c, str):
        m = re.match(r"^(<=|>=|<>|<|>|=)(.*)$", c, re.S)
        op, rest = (m.group(1), m.group(2)) if m else ("=", c)
        operand = _operand(rest)
    if operand is None:
        operand = ""
    if isinstance(operand, bool):
        operand = "TRUE" if operand else "FALSE"
    rx = _wild(operand) if isinstance(operand, str) and op in ("=", "<>") and _has_wild(operand) else None

    def pred(v) -> bool:
        if isinstance(v, XlErr):
            return False
        if isinstance(operand, str):
            sv = "" if v is None else text(v) if not isinstance(v, str) else v
            if op in ("=", "<>"):
                hit = bool(rx.fullmatch(sv)) if rx else sv.casefold() == operand.casefold()
                return hit if op == "=" else not hit
            if not isinstance(v, str):
                return False
            a, b = sv.casefold(), operand.casefold()
        else:
            if isinstance(v, str) and _NUM.match(v.strip()):
                v = float(v)
            if not is_num(v):
                return op == "<>"
            a, b = v, operand
        return {"=": a == b, "<>": a != b, "<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]
    return pred


# ───────────────────────────── agregados ─────────────────────────────
def _nums(args):
    """Números de los argumentos: en rangos solo cuentan los números (texto y vacíos se ignoran); un escalar se convierte."""
    for a in args:
        if isinstance(a, Rng):
            for x in a.flat():
                if isinstance(x, XlErr):
                    raise XlError(x.code)
                if is_num(x):
                    yield x
        else:
            yield num(a)


def f_sum(*a):
    return fin(sum(_nums(a)))


def f_average(*a):
    xs = list(_nums(a))
    if not xs:
        raise XlError("#DIV/0!")
    return fin(sum(xs) / len(xs))


def f_min(*a):
    xs = list(_nums(a))
    return min(xs) if xs else 0


def f_max(*a):
    xs = list(_nums(a))
    return max(xs) if xs else 0


def f_count(*a):
    n = 0
    for x in a:
        if isinstance(x, Rng):
            n += sum(1 for y in x.flat() if is_num(y))
        else:
            try:
                num(x)
                n += 1
            except XlError:
                pass
    return n


def f_counta(*a):
    n = 0
    for x in a:
        n += sum(1 for y in x.flat() if y is not None and y != "") if isinstance(x, Rng) else (0 if sc(x) in (None, "") else 1)
    return n


def f_product(*a):
    p = 1
    for x in _nums(a):
        p *= x
    return fin(p)


def f_median(*a):
    xs = sorted(_nums(a))
    if not xs:
        raise XlError("#NUM!")
    m = len(xs) // 2
    return xs[m] if len(xs) % 2 else (xs[m - 1] + xs[m]) / 2


def _rnd(x, n, mode):
    n = int(num(n))
    if not -15 <= n <= 15:
        raise XlError("#NUM!")
    try:
        q = Decimal(1).scaleb(-n)
        return float(Decimal(repr(float(x))).quantize(q, rounding=mode)) if n > 0 else int(Decimal(repr(float(x))).quantize(q, rounding=mode))
    except (InvalidOperation, ValueError, OverflowError):
        raise XlError("#NUM!") from None


def f_round(x, n=0):
    return _rnd(num(x), n, ROUND_HALF_UP)


def f_roundup(x, n=0):
    return _rnd(num(x), n, ROUND_UP)


def f_rounddown(x, n=0):
    return _rnd(num(x), n, ROUND_DOWN)


def f_int(x):
    return math.floor(num(x))


def f_abs(x):
    return abs(num(x))


def f_mod(a, b):
    a, b = num(a), num(b)
    if b == 0:
        raise XlError("#DIV/0!")
    return a - b * math.floor(a / b)


def f_power(a, b):
    a, b = num(a), num(b)
    if a == 0 and b < 0:
        raise XlError("#DIV/0!")
    try:
        return fin(float(a) ** b)
    except OverflowError:
        raise XlError("#NUM!") from None


def f_sqrt(x):
    x = num(x)
    if x < 0:
        raise XlError("#NUM!")
    return math.sqrt(x)


# ───────────────────────────── lógicas ─────────────────────────────
def l_if(ctx, a):
    c = truthy(ctx.arg(a[0]))
    if c:
        return ctx.arg(a[1])
    return ctx.arg(a[2]) if len(a) > 2 else False


def l_iferror(ctx, a):
    try:
        v = ctx.arg(a[0])
        if isinstance(v, Rng) and v.h == 1 and v.w == 1:
            v = v.rows[0][0]
        if isinstance(v, XlErr):
            raise XlError(v.code)
        return v
    except XlError:
        return ctx.arg(a[1])


def l_iserror(ctx, a):
    try:
        sc(ctx.arg(a[0]))
        return False
    except XlError:
        return True


def l_ifs(ctx, a):
    if len(a) % 2:
        raise XlError("#ERR!")
    for i in range(0, len(a), 2):
        if truthy(ctx.arg(a[i])):
            return ctx.arg(a[i + 1])
    raise XlError("#N/A")


def f_and(*a):
    vs = [truthy(x) for x in _logic_args(a)]
    if not vs:
        raise XlError("#VALUE!")
    return all(vs)


def f_or(*a):
    vs = [truthy(x) for x in _logic_args(a)]
    if not vs:
        raise XlError("#VALUE!")
    return any(vs)


def _logic_args(a):
    for x in a:
        if isinstance(x, Rng):
            for y in x.flat():
                if isinstance(y, XlErr):
                    raise XlError(y.code)
                if y is not None and y != "" and not isinstance(y, str):
                    yield y
        else:
            yield sc(x)


def f_not(x):
    return not truthy(x)


def f_isblank(x):
    return sc(x) is None


def f_isnumber(x):
    return is_num(sc(x))


def f_istext(x):
    v = sc(x)
    return isinstance(v, str) and v != ""


# ───────────────────────────── condicionales ─────────────────────────────
def _rng(x) -> Rng:
    if not isinstance(x, Rng):
        raise XlError("#VALUE!")
    return x


def _matches(pairs) -> list[tuple[int, int]]:
    """[(rango, criterio), …] → posiciones (fila, col) donde TODOS los criterios se cumplen. Los rangos deben tener la misma forma."""
    first = _rng(pairs[0][0])
    preds = [(_rng(r), make_crit(c)) for r, c in pairs]
    for r, _ in preds:
        if r.h != first.h or r.w != first.w:
            raise XlError("#VALUE!")
    return [(i, j) for i in range(first.h) for j in range(first.w) if all(p(r.rows[i][j]) for r, p in preds)]


def f_countif(rng, crit):
    return len(_matches([(rng, crit)]))


def f_countifs(*a):
    if len(a) < 2 or len(a) % 2:
        raise XlError("#ERR!")
    return len(_matches([(a[i], a[i + 1]) for i in range(0, len(a), 2)]))


def _sum_at(target: Rng, pos):
    tot = 0
    for i, j in pos:
        v = target.rows[i][j] if i < target.h and j < target.w else None
        if isinstance(v, XlErr):
            raise XlError(v.code)
        if is_num(v):
            tot += v
    return tot


def f_sumif(rng, crit, srng=None):
    pos = _matches([(rng, crit)])
    return fin(_sum_at(_rng(srng) if srng is not None else rng, pos))


def f_sumifs(srng, *a):
    if len(a) < 2 or len(a) % 2:
        raise XlError("#ERR!")
    pos = _matches([(a[i], a[i + 1]) for i in range(0, len(a), 2)])
    s = _rng(srng)
    return fin(_sum_at(s, pos))


def _avg_at(target: Rng, pos):
    xs = []
    for i, j in pos:
        v = target.rows[i][j] if i < target.h and j < target.w else None
        if isinstance(v, XlErr):
            raise XlError(v.code)
        if is_num(v):
            xs.append(v)
    if not xs:
        raise XlError("#DIV/0!")
    return sum(xs) / len(xs)


def f_averageif(rng, crit, arng=None):
    return fin(_avg_at(_rng(arng) if arng is not None else rng, _matches([(rng, crit)])))


def f_averageifs(arng, *a):
    if len(a) < 2 or len(a) % 2:
        raise XlError("#ERR!")
    return fin(_avg_at(_rng(arng), _matches([(a[i], a[i + 1]) for i in range(0, len(a), 2)])))


# ───────────────────────────── búsqueda ─────────────────────────────
def _eq(a, b) -> bool:
    if isinstance(a, XlErr) or isinstance(b, XlErr):
        return False
    if a is None or a == "":
        return b is None or b == ""
    if is_num(a) and is_num(b):
        return a == b
    if isinstance(a, str) and isinstance(b, str):
        return a.casefold() == b.casefold()
    return isinstance(a, bool) and isinstance(b, bool) and a == b


def _find(key, vals: list, mode: int, rev: bool = False, wild: bool = False):
    """Índice de `key` en `vals`. mode 0 exacto; -1 exacto o el siguiente menor; 1 exacto o el siguiente mayor. None si no hay."""
    idx = range(len(vals) - 1, -1, -1) if rev else range(len(vals))
    rx = _wild(key) if wild and isinstance(key, str) and _has_wild(key) else None
    for i in idx:
        v = vals[i]
        if (rx.fullmatch(v) if rx and isinstance(v, str) else _eq(v, key)):
            return i
    if mode == 0:
        return None
    best = None
    for i in idx:
        v = vals[i]
        if v is None or isinstance(v, XlErr) or _rank(v) != _rank(key):
            continue
        c = compare(v, key)
        if (mode == -1 and c < 0 and (best is None or compare(v, vals[best]) > 0)) or (mode == 1 and c > 0 and (best is None or compare(v, vals[best]) < 0)):
            best = i
    return best


def f_vlookup(key, table, col, approx=True):
    t, k, col = _rng(table), sc(key), int(num(col))
    if col < 1 or col > t.w:
        raise XlError("#REF!")
    keys = [r[0] for r in t.rows]
    if truthy(approx):
        i = _approx_sorted(k, keys)
    else:
        i = _find(k, keys, 0, wild=True)
    if i is None:
        raise XlError("#N/A")
    return _cell(t.rows[i][col - 1])


def _approx_sorted(k, keys):
    """Búsqueda aproximada de VLOOKUP/MATCH 1: último valor ≤ k en una lista ascendente (se detiene al pasarse)."""
    best = None
    for i, v in enumerate(keys):
        if v is None or isinstance(v, XlErr) or _rank(v) != _rank(k):
            continue
        if compare(v, k) <= 0:
            best = i
        else:
            break
    return best


def _cell(v):
    if isinstance(v, XlErr):
        raise XlError(v.code)
    return v


def f_hlookup(key, table, row, approx=True):
    t, k, row = _rng(table), sc(key), int(num(row))
    if row < 1 or row > t.h:
        raise XlError("#REF!")
    keys = t.rows[0]
    i = _approx_sorted(k, keys) if truthy(approx) else _find(k, keys, 0, wild=True)
    if i is None:
        raise XlError("#N/A")
    return _cell(t.rows[row - 1][i])


def _vec(r: Rng) -> list:
    if r.h != 1 and r.w != 1:
        raise XlError("#VALUE!")
    return list(r.flat())


def f_match(key, rng, mtype=1):
    k, vals, t = sc(key), _vec(_rng(rng)), int(num(mtype))
    if t == 0:
        i = _find(k, vals, 0, wild=True)
    elif t > 0:
        i = _approx_sorted(k, vals)
    else:
        i = _find(k, vals, 1)
    if i is None:
        raise XlError("#N/A")
    return i + 1


def f_index(rng, row, col=None):
    r = _rng(rng)
    i = int(num(row))
    if col is None:
        if r.w == 1:
            j = 1
        elif r.h == 1:
            i, j = 1, i
        else:
            raise XlError("#REF!")
    else:
        j = int(num(col))
    if i < 1 or j < 1 or i > r.h or j > r.w:
        raise XlError("#REF!")
    return _cell(r.rows[i - 1][j - 1])


def f_xlookup(key, look, ret, not_found=None, match_mode=0, search_mode=1):
    k, lv, rv = sc(key), _vec(_rng(look)), _vec(_rng(ret))
    if len(lv) != len(rv):
        raise XlError("#VALUE!")
    mm, sm = int(num(match_mode)), int(num(search_mode))
    if mm not in (-1, 0, 1, 2) or sm not in (1, -1, 2, -2):
        raise XlError("#VALUE!")
    i = _find(k, lv, 0 if mm in (0, 2) else mm, rev=sm < 0, wild=mm == 2)
    if i is None:
        if not_found is None:
            raise XlError("#N/A")
        return sc(not_found)
    return _cell(rv[i])


# ───────────────────────────── fechas ─────────────────────────────
def f_date(y, m, d):
    y, m, d = int(num(y)), int(num(m)), int(num(d))
    if 0 <= y < 1900:
        y += 1900
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    if not 1 <= y <= 9999:
        raise XlError("#NUM!")
    return date_to_serial(_dt.date(y, m, 1)) + d - 1


def f_year(x):
    return serial_to_date(num(x)).year


def f_month(x):
    return serial_to_date(num(x)).month


def f_day(x):
    return serial_to_date(num(x)).day


def _add_months(d: _dt.date, n: int) -> _dt.date:
    t = d.year * 12 + d.month - 1 + n
    y, m = divmod(t, 12)
    if not 1 <= y <= 9999:
        raise XlError("#NUM!")
    last = (_dt.date(y + (m == 11), (m + 1) % 12 + 1, 1) - _dt.timedelta(days=1)).day
    return _dt.date(y, m + 1, min(d.day, last))


def f_edate(x, n):
    return date_to_serial(_add_months(serial_to_date(num(x)), int(num(n))))


def f_eomonth(x, n):
    d = _add_months(serial_to_date(num(x)), int(num(n)))
    nxt = _add_months(d.replace(day=1), 1)
    return date_to_serial(nxt) - 1


def f_weekday(x, t=1):
    wd = serial_to_date(num(x)).weekday()            # lunes = 0
    t = int(num(t))
    if t == 1:
        return (wd + 1) % 7 + 1
    if t == 2:
        return wd + 1
    if t == 3:
        return wd
    raise XlError("#NUM!")


def f_days(end, start):
    return int(num(end)) - int(num(start))


def f_datedif(a, b, unit):
    d1, d2, u = serial_to_date(num(a)), serial_to_date(num(b)), text(unit).upper()
    if d1 > d2:
        raise XlError("#NUM!")
    if u == "D":
        return (d2 - d1).days
    months = (d2.year - d1.year) * 12 + d2.month - d1.month - (1 if d2.day < d1.day else 0)
    if u == "M":
        return months
    if u == "Y":
        return months // 12
    raise XlError("#NUM!")


# ───────────────────────────── texto ─────────────────────────────
def _n(x, lo=0):
    n = int(num(x))
    if n < lo:
        raise XlError("#VALUE!")
    return n


def f_left(s, n=1):
    return text(s)[:_n(n)]


def f_right(s, n=1):
    n = _n(n)
    return text(s)[-n:] if n else ""


def f_mid(s, start, n):
    st = _n(start, 1)
    return text(s)[st - 1:st - 1 + _n(n)]


def f_len(s):
    return len(text(s))


def f_upper(s):
    return text(s).upper()


def f_lower(s):
    return text(s).lower()


def f_proper(s):
    return re.sub(r"[^\W\d_]+", lambda m: m.group(0).capitalize(), text(s))


def f_trim(s):
    return re.sub(r" +", " ", text(s)).strip(" ")


def f_concat(*a):
    out = []
    for x in a:
        out += [text(y) for y in x.flat()] if isinstance(x, Rng) else [text(x)]
    return cap("".join(out))


def f_textjoin(delim, ignore_empty, *a):
    d, ig = text(delim), truthy(ignore_empty)
    parts = []
    for x in a:
        for y in (x.flat() if isinstance(x, Rng) else [x]):
            t = text(y)
            if t == "" and ig:
                continue
            parts.append(t)
    return cap(d.join(parts))


def f_substitute(s, old, new, inst=None):
    s, o, n = text(s), text(old), text(new)
    if not o:
        return s
    if inst is None:
        return cap(s.replace(o, n))
    k, pos, seen = _n(inst, 1), 0, 0
    while True:
        i = s.find(o, pos)
        if i < 0:
            return s
        seen += 1
        if seen == k:
            return cap(s[:i] + n + s[i + len(o):])
        pos = i + len(o)


def f_find(sub, s, start=1):
    i = text(s).find(text(sub), _n(start, 1) - 1)
    if i < 0:
        raise XlError("#VALUE!")
    return i + 1


def f_search(sub, s, start=1):
    i = text(s).casefold().find(text(sub).casefold(), _n(start, 1) - 1)
    if i < 0:
        raise XlError("#VALUE!")
    return i + 1


def f_exact(a, b):
    return text(a) == text(b)


def f_value(s):
    return num(s)


def f_rept(s, n):
    s, n = text(s), _n(n)
    if len(s) * n > MAX_STR:
        raise XlError("#VALUE!")
    return s * n


_FMT_NUM = re.compile(r"^(#,##)?0(\.0+)?(%)?$|^(#,##)?#(\.0+)?$")
_FMT_DATE = re.compile(r"yyyy|yy|mm|dd|m|d", re.I)


def f_text(v, fmt):
    fmt = text(fmt)
    x = num(v)
    if re.search(r"[ydYD]", fmt):
        if not re.fullmatch(r"[ymdYMD\-/. :]+", fmt):
            raise XlError("#VALUE!")
        d = serial_to_date(x)
        rep = {"yyyy": f"{d.year:04d}", "yy": f"{d.year % 100:02d}", "mm": f"{d.month:02d}", "dd": f"{d.day:02d}", "m": str(d.month), "d": str(d.day)}
        return _FMT_DATE.sub(lambda m: rep[m.group(0).lower()], fmt)
    m = re.fullmatch(r"(#,##)?[0#](?:\.(0+))?(%)?", fmt)
    if not m:
        raise XlError("#VALUE!")
    dec = len(m.group(2) or "")
    if m.group(3):
        x = x * 100
    s = f"{x:,.{dec}f}" if m.group(1) else f"{x:.{dec}f}"
    return s + ("%" if m.group(3) else "")


def l_today(ctx, a):
    return date_to_serial(ctx.b.today or _dt.date.today())


def f_true():
    return True


def f_false():
    return False


INF = 255
# nombre: (función, perezosa, mín, máx)
FUNCS: dict[str, tuple] = {
    "SUM": (f_sum, False, 1, INF), "AVERAGE": (f_average, False, 1, INF), "MIN": (f_min, False, 1, INF), "MAX": (f_max, False, 1, INF),
    "COUNT": (f_count, False, 1, INF), "COUNTA": (f_counta, False, 1, INF), "PRODUCT": (f_product, False, 1, INF), "MEDIAN": (f_median, False, 1, INF),
    "ROUND": (f_round, False, 1, 2), "ROUNDUP": (f_roundup, False, 1, 2), "ROUNDDOWN": (f_rounddown, False, 1, 2), "INT": (f_int, False, 1, 1),
    "ABS": (f_abs, False, 1, 1), "MOD": (f_mod, False, 2, 2), "POWER": (f_power, False, 2, 2), "SQRT": (f_sqrt, False, 1, 1),
    "IF": (l_if, True, 2, 3), "IFERROR": (l_iferror, True, 2, 2), "IFS": (l_ifs, True, 2, INF), "ISERROR": (l_iserror, True, 1, 1),
    "AND": (f_and, False, 1, INF), "OR": (f_or, False, 1, INF), "NOT": (f_not, False, 1, 1), "TRUE": (f_true, False, 0, 0), "FALSE": (f_false, False, 0, 0),
    "ISBLANK": (f_isblank, False, 1, 1), "ISNUMBER": (f_isnumber, False, 1, 1), "ISTEXT": (f_istext, False, 1, 1),
    "COUNTIF": (f_countif, False, 2, 2), "COUNTIFS": (f_countifs, False, 2, INF), "SUMIF": (f_sumif, False, 2, 3), "SUMIFS": (f_sumifs, False, 3, INF),
    "AVERAGEIF": (f_averageif, False, 2, 3), "AVERAGEIFS": (f_averageifs, False, 3, INF),
    "VLOOKUP": (f_vlookup, False, 3, 4), "HLOOKUP": (f_hlookup, False, 3, 4), "XLOOKUP": (f_xlookup, False, 3, 6),
    "INDEX": (f_index, False, 2, 3), "MATCH": (f_match, False, 2, 3),
    "TODAY": (l_today, True, 0, 0), "DATE": (f_date, False, 3, 3), "YEAR": (f_year, False, 1, 1), "MONTH": (f_month, False, 1, 1), "DAY": (f_day, False, 1, 1),
    "EDATE": (f_edate, False, 2, 2), "EOMONTH": (f_eomonth, False, 2, 2), "WEEKDAY": (f_weekday, False, 1, 2), "DAYS": (f_days, False, 2, 2),
    "DATEDIF": (f_datedif, False, 3, 3),
    "LEFT": (f_left, False, 1, 2), "RIGHT": (f_right, False, 1, 2), "MID": (f_mid, False, 3, 3), "LEN": (f_len, False, 1, 1),
    "UPPER": (f_upper, False, 1, 1), "LOWER": (f_lower, False, 1, 1), "PROPER": (f_proper, False, 1, 1), "TRIM": (f_trim, False, 1, 1),
    "CONCAT": (f_concat, False, 1, INF), "CONCATENATE": (f_concat, False, 1, INF), "TEXTJOIN": (f_textjoin, False, 3, INF),
    "SUBSTITUTE": (f_substitute, False, 3, 4), "FIND": (f_find, False, 2, 3), "SEARCH": (f_search, False, 2, 3), "EXACT": (f_exact, False, 2, 2),
    "VALUE": (f_value, False, 1, 1), "REPT": (f_rept, False, 2, 2), "TEXT": (f_text, False, 2, 2),
}
# Funciones que Excel guarda con el prefijo _xlfn. en el archivo.
XLFN = frozenset({"XLOOKUP", "CONCAT", "TEXTJOIN", "IFS", "DAYS"})
