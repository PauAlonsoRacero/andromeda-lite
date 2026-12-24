"""source_ground.py — «solo con mis fuentes»: cada cifra de un entregable apunta a la celda, la página o el apartado del que sale, o no se publica.

El modelo escribe y propone citas; quien decide es el código. Para cada frase con cifras busca esas cifras en los archivos: si están, pone la cita
exacta (aunque el modelo la haya olvidado o equivocado); si no están en ningún sitio, la frase no tiene respaldo y se quita o se pide otra vez.
Las frases sin cifras se aceptan si comparten vocabulario con un trozo concreto. Formatos: `[ventas.xlsx!Enero!B4]`, `[informe.pdf p.3]`,
`[acta.docx §2]` y `[DuckDB]` para lo que ha calculado una consulta sobre los datos (sumas, medias, totales por grupo)."""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from app.environments.file_slicer import Slice, words

DUCK = "DuckDB"
CITE = re.compile(r"\s?\[((?:DuckDB)|[^\[\]\n]{1,140}?(?:![^\[\]\n]{1,60}| p\.\d{1,4}| §\d{1,4}))\]")
_NUM = re.compile(r"(?<![\w.,])[-−]?\d+(?:[.,\u202f\u00a0 ]\d{3})*(?:[.,]\d+)?(?![\w]*\d)")
_ESCALA = re.compile(r"\s?(?:(mil millones|billones?|billion|bn|milliarden?|milliards?)|(millon\w*|million\w*|mio|M(?=\s?[€$£]|\b))|(mil|thousand|k(?=\s?[€$£]|\b)|tausend|mille))(?!\w)", re.I)
MIN_OVERLAP = 0.34


@dataclass
class Fact:
    """Una cifra de la fuente y dónde está."""
    value: float
    ref: str
    words: frozenset = frozenset()


@dataclass
class Report:
    cited: int = 0
    dropped: list[str] = field(default_factory=list)      # frases sin respaldo, tal cual
    why: list[str] = field(default_factory=list)          # el motivo de cada una
    refs: list[str] = field(default_factory=list)


def variants(raw: str) -> set[float]:
    """Lo que puede querer decir una cifra escrita: «1.234» es 1234 en español y 1,234 en inglés."""
    t = re.sub(r"[\u202f\u00a0 ]", "", raw.replace("−", "-"))
    out: set[float] = set()
    for miles, dec in ((".", ","), (",", ".")):
        s = t.replace(miles, "") if re.fullmatch(rf"-?\d{{1,3}}(?:{re.escape(miles)}\d{{3}})+(?:{re.escape(dec)}\d+)?", t) else t
        s = s.replace(dec, ".")
        if re.fullmatch(r"-?\d+(?:\.\d+)?", s):
            out.add(float(s))
    return out


def _decimals(raw: str) -> int:
    m = re.search(r"[.,](\d+)$", raw)
    return len(m.group(1)) if m and len(m.group(1)) != 3 else 0


def numbers(t: str) -> list[tuple[str, set[float], float]]:
    """(texto, valores posibles, tolerancia por redondeo) de cada cifra. Se ignoran las de dentro de una cita y los ordinales de lista."""
    limpio = re.sub(r"^\s*\d{1,2}[.)]\s", "", CITE.sub("", t))
    out = []
    for m in _NUM.finditer(limpio):
        raw, resto = m.group(0), limpio[m.end():m.end() + 24]
        e = _ESCALA.match(resto)
        k = next((f for g, f in zip(e.groups(), (1e9, 1e6, 1e3), strict=True) if g), 1.0) if e else 1.0
        tol = 0.5 * 10 ** -_decimals(raw) * k
        vs = {v * k for v in variants(raw)}
        if re.match(r"\s?[%‰]", resto):
            vs |= {v / 100 for v in vs}
        out.append((raw, vs, tol))
    return out


def near(valor: float, vs: set[float], tol: float) -> bool:
    """¿Es esa cifra, redondeada como mucho a lo escrito? «300 %» también se busca como 3, y ahí el margen es cien veces menor."""
    return any(abs(valor - v) <= max(1e-9, min(tol / 100 if any(abs(v * 100 - x) < 1e-9 for x in vs) else tol, abs(v) * 0.05 if v else tol)) for v in vs)


class Sources:
    """Los archivos de la persona, indexados por cifra y por vocabulario."""

    def __init__(self, slices: list[Slice], computed: list[tuple[str, float]] | None = None, given: str = ""):
        self.slices, self.computed = slices, computed or []
        self.refs = {s.ref for s in slices} | ({DUCK} if self.computed else set())
        self.files = list(dict.fromkeys(s.file for s in slices))
        self.given = {round(v, 6) for _, vs, _ in numbers(given) for v in vs}          # lo que dice la propia petición no necesita cita
        self._cells: dict[str, object] = {}
        self.facts: list[Fact] = []
        for s in slices:
            pre = s.ref.rsplit("!", 1)[0] if s.cells else ""
            filas: dict[str, frozenset] = {}
            cab = {re.match(r"[A-Z]+", a).group(0): str(v) for a, v in reversed(list(s.cells.items())) if isinstance(v, str)} if s.cells else {}      # type: ignore[union-attr]
            for a, v in s.cells.items():
                self._cells[f"{pre}!{a}"] = v
                f = re.sub(r"[A-Z]+", "", a)
                if f not in filas:
                    filas[f] = frozenset(w for b, x in s.cells.items() if isinstance(x, str) and re.sub(r"[A-Z]+", "", b) == f for w in words(x))
                c = re.match(r"[A-Z]+", a).group(0)                                    # type: ignore[union-attr]
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    self.facts.append(Fact(float(v), f"{pre}!{a}", filas[f] | frozenset(words(cab.get(c, ""))) | frozenset(words(s.sheet))))
                elif isinstance(v, str):
                    self.facts += [Fact(x, f"{pre}!{a}", filas[f]) for _, vs, _ in numbers(v) for x in vs]
            if not s.cells:
                for frase in sentences(s.text):
                    ws = frozenset(words(frase))
                    self.facts += [Fact(x, s.ref, ws) for _, vs, _ in numbers(frase) for x in vs]
        self.facts += [Fact(v, DUCK, frozenset(words(t))) for t, v in self.computed]
        self._bag = [(s.ref, frozenset(words(s.text))) for s in slices]

    def valid(self, ref: str) -> bool:
        """¿Existe esa dirección? Una celda o un rango dentro de lo leído, una página, un apartado."""
        if ref in self.refs or ref in self._cells:
            return True
        m = re.fullmatch(r"(.+)!([A-Z]{1,3})(\d{1,7}):([A-Z]{1,3})(\d{1,7})", ref)
        return bool(m and any(k.startswith(m.group(1) + "!") for k in self._cells))

    def value(self, ref: str):
        """Lo que dice esa celda, para enseñarlo o comprobarlo."""
        return self._cells.get(ref)

    def where(self, vs: set[float], tol: float, ctx: frozenset) -> str | None:
        """La mejor dirección de una cifra: misma cifra y, si está en varios sitios, donde coincide más vocabulario. Lo leído gana a lo calculado."""
        cand = [f for f in self.facts if near(f.value, vs, tol)]
        if not cand:
            return None
        mejor = max(cand, key=lambda f: (len(f.words & ctx), min(abs(f.value - v) for v in vs) < 1e-9, f.ref != DUCK))
        if not mejor.words & ctx and all(abs(v) < 100 and v == int(v) for v in vs if abs(mejor.value - v) <= max(1e-9, tol)):
            return None                                                # un «3» suelto está en cualquier tabla: sin nada más en común no es un respaldo
        return mejor.ref

    def about(self, ctx: frozenset) -> str | None:
        """El trozo que habla de lo mismo que una frase sin cifras, o None si ninguno comparte bastante vocabulario."""
        if len(ctx) < 2 or not self._bag:
            return None
        ref, bag = max(self._bag, key=lambda x: len(ctx & x[1]))
        return ref if len(ctx & bag) / len(ctx) >= MIN_OVERLAP and len(ctx & bag) >= 2 else None


def sentences(t: str) -> list[str]:
    return [x for x in re.split(r"(?<=[.!?。！？])(?=\s+[^\s\d%])|(?<=\])(?=\s+[A-ZÀ-Ý¿¡])|\n+", t) if x and x.strip()]


def refs_in(t: str) -> list[str]:
    return [m.group(1).strip() for m in CITE.finditer(t or "")]


def check(frase: str, src: Sources, context: str = "") -> tuple[list[str], str]:
    """(citas correctas de una frase, por qué no vale). Sin motivo y sin citas: no afirma nada que haya que respaldar."""
    ctx = frozenset(words(CITE.sub("", frase))) | frozenset(words(context))
    citas: list[str] = []
    dadas = [r for r in refs_in(frase) if src.valid(r)]
    for raw, vs, tol in numbers(frase):
        if any(round(v, 6) in src.given for v in vs):
            continue
        propia = next((r for r in dadas if any(f.ref == r and near(f.value, vs, tol) for f in src.facts)), None)
        ref = propia or src.where(vs, tol, ctx)
        if ref is None:
            return [], f"la cifra {raw} no está en los archivos"
        citas.append(ref)
    if not citas:
        if dadas:
            citas = dadas
        elif len(frozenset(words(CITE.sub("", frase)))) >= 4:
            ref = src.about(frozenset(words(CITE.sub("", frase))))
            if ref is None:
                return [], "no se apoya en ningún archivo"
            citas = [ref]
    return list(dict.fromkeys(citas)), ""


def cite_text(t: str, src: Sources, rep: Report, *, inline: bool = True, context: str = "", fixes: dict[str, str] | None = None) -> str:
    """El texto con sus citas exactas. Lo que no tiene respaldo se cambia por su corrección (`fixes`), si la hay y vale; si no, se quita y se apunta en `rep`."""
    out = []
    for frase in sentences(t):
        citas, motivo = check(frase, src, context)
        limpia = CITE.sub("", frase).rstrip()
        if motivo and (otra := (fixes or {}).get(limpia.strip())):
            citas, motivo = check(otra, src, context)
            limpia = CITE.sub("", otra).rstrip()
        if motivo:
            rep.dropped.append(limpia.strip())
            rep.why.append(motivo)
            continue
        rep.cited += bool(citas)
        rep.refs += [c for c in citas if c not in rep.refs]
        if inline and citas:
            m = re.search(r"[.!?。！？;:]*$", limpia)
            limpia = limpia[:m.start()] + "".join(f" [{c}]" for c in citas[:4]) + m.group(0)          # type: ignore[union-attr]
        out.append(limpia)
    return re.sub(r"[ \t]{2,}", " ", "\n".join(x for x in out) if "\n" in t.strip() else " ".join(x.strip() for x in out)).strip()


def compute(slices: list[Slice], query: Callable[[str, str], dict] | None) -> list[tuple[str, float]]:
    """Totales, medias y totales por grupo de cada tabla. `query(archivo!pestaña, sql)` → {columns, data} los calcula con DuckDB (o el motor SQLite de la
    app empaquetada); sin él, no hay cifras calculadas."""
    out: list[tuple[str, float]] = []
    q = lambda c: '"' + str(c).replace('"', '""') + '"'                        # noqa: E731
    num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)    # noqa: E731
    for clave in dict.fromkeys(s.ref.rsplit("!", 1)[0] for s in slices if s.cells) if query else ():
        hoja = clave.partition("!")[2] or clave
        try:
            r = query(clave, "SELECT * FROM data LIMIT 60")                    # type: ignore[misc]
            col = {c: [f[i] for f in r["data"] if f[i] is not None] for i, c in enumerate(r["columns"])}
            nums = [c for c, vs in col.items() if vs and all(map(num, vs))][:8]
            grupos = [c for c, vs in col.items() if vs and all(isinstance(v, str) for v in vs)][:2]
            for c in nums:
                fila = query(clave, f"SELECT sum({q(c)}), avg({q(c)}), min({q(c)}), max({q(c)}), count({q(c)}) FROM data")["data"][0]        # type: ignore[misc]  # nosec B608 — nombre de columna entrecomillado; solo lectura
                out += [(f"{etiqueta} {c} {hoja}", float(v)) for etiqueta, v in zip(("total suma sum", "media promedio average", "mínimo min", "máximo max", "número de filas count"), fila, strict=False) if num(v)]
                for g in grupos:
                    filas = query(clave, f"SELECT {q(g)}, sum({q(c)}) FROM data WHERE {q(g)} IS NOT NULL GROUP BY 1 ORDER BY 2 DESC LIMIT 25")["data"]       # type: ignore[misc]  # nosec B608
                    if 1 < len(filas) < 25:
                        out += [(f"total suma {c} {g} {k} {hoja}", float(v)) for k, v in filas if num(v)]
        except (ValueError, IndexError, KeyError):
            continue
    return out[:400]


def render_computed(computed: list[tuple[str, float]], limit: int = 60) -> str:
    if not computed:
        return ""
    return f"[{DUCK}] Calculado sobre los datos:\n" + "\n".join(f"- {t} = {v:,.2f}".replace(",", " ").replace(".00", "") for t, v in computed[:limit])


RULE = ("SOLO CON ESTAS FUENTES. No uses nada que no esté en los archivos ni en la petición: si un dato falta, dilo sin inventarlo. Cada frase con una cifra o un hecho termina con su cita, "
        "copiando la dirección que va entre corchetes: la celda exacta de una hoja, [archivo.xlsx!Pestaña!B4]; la página de un PDF, [archivo.pdf p.3]; el apartado, [archivo.docx §2]; o [DuckDB] si es una cifra calculada.")
