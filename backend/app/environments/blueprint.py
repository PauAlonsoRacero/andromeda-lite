"""blueprint.py — Brief → Blueprint: qué se va a decir y con qué composición, ANTES de montar nada.

Un Blueprint es una lista de secciones; cada una elige uno de los nueve diseños bloqueados. «Bloqueado» quiere decir que la persona o el
modelo eligen el diseño y ponen el contenido, pero la posición sale de una retícula de 12 columnas que no se negocia: así no hay textos
encima de otros. La validación es estricta (campos de más o huecos obligatorios vacíos = error) y `lint` avisa de lo que incumple DESIGN.md."""
from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationError, field_validator, model_validator

LAYOUT_IDS = ("hero", "split_50_50", "kpi_3col", "comparison_table", "timeline", "data_story", "quote_full", "cards", "agenda")
LayoutId = Literal["hero", "split_50_50", "kpi_3col", "comparison_table", "timeline", "data_story", "quote_full", "cards", "agenda"]
ENVS = ("docs", "slides", "sheet", "design", "whiteboard", "data", "page")
EnvType = Literal["docs", "slides", "sheet", "design", "whiteboard", "data", "page"]
MAX_SECTIONS = 40
MAX_WORDS, IDEAL_WORDS = 60, 40
MIN_WHITESPACE = 0.35

# Retícula: 12 columnas × 12 filas dentro de los márgenes. {hueco: (columna, fila, columnas, filas)}
GRID: dict[str, dict[str, tuple[int, int, int, int]]] = {
    "hero": {"title": (0, 3, 10, 4), "subtitle": (0, 7, 8, 3)},
    "split_50_50": {"title": (0, 0, 12, 2), "left": (0, 3, 6, 8), "right": (6, 3, 6, 8)},
    "kpi_3col": {"title": (0, 0, 12, 2), "kpi_1": (0, 4, 4, 5), "kpi_2": (4, 4, 4, 5), "kpi_3": (8, 4, 4, 5)},
    "comparison_table": {"title": (0, 0, 12, 2), "table": (0, 3, 12, 8)},
    "timeline": {"title": (0, 0, 12, 2), "steps": (0, 4, 12, 6)},
    "data_story": {"title": (0, 0, 12, 2), "chart": (0, 3, 8, 8), "points": (8, 3, 4, 8)},
    "quote_full": {"quote": (1, 2, 10, 6), "author": (1, 9, 10, 1)},
    "cards": {"title": (0, 0, 12, 2), "cards": (0, 3, 12, 8)},
    "agenda": {"title": (0, 0, 4, 12), "points": (5, 1, 7, 10)},
}


class BlueprintError(ValueError):
    pass


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


Short = Annotated[str, Field(max_length=80)]
Point = Annotated[str, Field(min_length=1, max_length=160)]
Cell = Annotated[Short, BeforeValidator(lambda v: "" if v is None else str(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v)]      # un número en una celda es normal
Num = Annotated[float, Field(allow_inf_nan=False)]


class Kpi(_M):
    value: str = Field(min_length=1, max_length=24)
    label: str = Field(min_length=1, max_length=80)
    delta: str = Field("", max_length=40)


class Step(_M):
    when: str = Field("", max_length=30)
    title: str = Field(min_length=1, max_length=80)
    text: str = Field("", max_length=160)


class Card(_M):
    title: str = Field(min_length=1, max_length=60)
    text: str = Field("", max_length=160)
    icon: str = Field("", max_length=20)


class Table(_M):
    header: list[Short] = Field(min_length=1, max_length=8)
    rows: list[list[Cell]] = Field(min_length=1, max_length=12)

    @model_validator(mode="after")
    def _cuadra(self):
        if any(len(r) != len(self.header) for r in self.rows):
            raise ValueError(f"todas las filas llevan {len(self.header)} celdas, como la cabecera")
        return self


class Series(_M):
    name: str = Field(min_length=1, max_length=60)
    values: list[Num] = Field(min_length=1, max_length=20)


class Chart(_M):
    kind: Literal["bar", "line", "pie"] = "bar"
    categories: list[Annotated[str, Field(max_length=60)]] = Field(min_length=1, max_length=20)
    series: list[Series] = Field(min_length=1, max_length=5)

    @model_validator(mode="after")
    def _cuadra(self):
        if any(len(s.values) != len(self.categories) for s in self.series):
            raise ValueError(f"cada serie lleva {len(self.categories)} valores, uno por categoría")
        return self


class Section(_M):
    id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,23}$")
    layout_id: LayoutId
    title: str = Field("", max_length=120)
    subtitle: str = Field("", max_length=200)
    left_title: str = Field("", max_length=60)
    right_title: str = Field("", max_length=60)
    left: list[Point] = Field(default_factory=list, max_length=6)
    right: list[Point] = Field(default_factory=list, max_length=6)
    points: list[Point] = Field(default_factory=list, max_length=8)
    cards: list[Card] = Field(default_factory=list, max_length=6)
    kpis: list[Kpi] = Field(default_factory=list, max_length=3)
    table: Table | None = None
    steps: list[Step] = Field(default_factory=list, max_length=6)
    chart: Chart | None = None
    quote: str = Field("", max_length=300)
    author: str = Field("", max_length=80)
    source: str = Field("", max_length=200)
    sql: str = Field("", max_length=2000)                   # solo Datos: la consulta de la que salen las cifras
    notes: str = Field("", max_length=2000)

    @model_validator(mode="after")
    def _huecos(self):
        falta = {"hero": [] if self.title else ["title"], "split_50_50": [k for k in ("title", "left", "right") if not getattr(self, k)],
                 "kpi_3col": [] if self.title and (len(self.kpis) == 3 or self.sql) else ["title y 3 kpis"],
                 "comparison_table": [] if self.title and (self.table or self.sql) else ["title y table"],
                 "timeline": [] if self.title and len(self.steps) >= 2 else ["title y al menos 2 steps"],
                 "data_story": [] if self.title and (self.chart or self.sql) else ["title y chart"], "quote_full": [] if self.quote else ["quote"],
                 "cards": [] if self.title and len(self.cards) >= 2 else ["title y al menos 2 cards"], "agenda": [] if self.title and len(self.points) >= 2 else ["title y al menos 2 points"]}[self.layout_id]
        if falta:
            raise ValueError(f"«{self.layout_id}» necesita {', '.join(falta)}")
        return self


# Para los modelos: el mismo contrato sin patrones ni topes (las gramáticas locales no los admiten todos); lo que se pase lo corrige la validación.
_S, _L = {"type": "string"}, {"type": "array", "items": {"type": "string"}}
SECTION_SCHEMA = {"type": "object", "required": ["layout_id", "title"], "properties": {
    "layout_id": {"type": "string", "enum": list(LAYOUT_IDS)}, "title": _S, "subtitle": _S, "left_title": _S, "left": _L, "right_title": _S, "right": _L, "points": _L, "quote": _S, "author": _S, "source": _S, "notes": _S, "sql": _S,
    "cards": {"type": "array", "items": {"type": "object", "required": ["title", "text"], "properties": {"title": _S, "text": _S}}},
    "kpis": {"type": "array", "items": {"type": "object", "required": ["value", "label"], "properties": {"value": _S, "label": _S, "delta": _S}}},
    "steps": {"type": "array", "items": {"type": "object", "required": ["title"], "properties": {"when": _S, "title": _S, "text": _S}}},
    "table": {"type": "object", "required": ["header", "rows"], "properties": {"header": _L, "rows": {"type": "array", "items": _L}}},
    "chart": {"type": "object", "required": ["kind", "categories", "series"], "properties": {"kind": {"type": "string", "enum": ["bar", "line", "pie"]}, "categories": _L, "series": {
        "type": "array", "items": {"type": "object", "required": ["name", "values"], "properties": {"name": _S, "values": {"type": "array", "items": {"type": "number"}}}}}}}}}
LAYOUT_DOC = ("Cada sección usa UN diseño (layout_id) y rellena solo sus campos:\n"
           "- hero: title, subtitle. Apertura o mensaje único.\n- split_50_50: title, left_title, left, right_title y right (2 a 5 frases cortas cada lado). Dos caras de un tema.\n"
           "- kpi_3col: title y EXACTAMENTE 3 kpis {value, label, delta}.\n- comparison_table: title y table {header, rows}: cada fila con tantas celdas como la cabecera.\n"
           "- timeline: title y 2 a 6 steps {when, title, text}. Fases, proceso o historia.\n- data_story: title, chart {kind, categories, series[{name, values}]} y points (conclusiones).\n"
           "- cards: title y 3 a 6 cards {title, text}. Ideas del mismo rango: pilares, ventajas, servicios.\n- agenda: title y 3 a 8 points. Índice de lo que viene.\n- quote_full: quote y author. Solo citas que estén en los datos.\n")


class Brief(_M):
    title: str = Field(min_length=1, max_length=200)
    goal: str = Field("", max_length=600)
    audience: str = Field("", max_length=200)
    lang: str = Field("es", pattern=r"^[a-z]{2}$")
    points: list[Annotated[str, Field(min_length=1, max_length=400)]] = Field(default_factory=list, max_length=30)
    source: str = Field("", max_length=400)                 # Datos: archivo del proyecto (CSV, Parquet, JSON o XLSX)
    sections: list[Section] = Field(default_factory=list, max_length=MAX_SECTIONS)


class Blueprint(_M):
    version: Literal[1] = 1
    env_type: EnvType
    title: str = Field(min_length=1, max_length=200)
    lang: str = Field("es", pattern=r"^[a-z]{2}$")
    theme: str = Field("editorial_paper", pattern=r"^[a-z_]{1,40}$")
    brand: str | None = Field(None, pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")
    source: str = Field("", max_length=400)
    sections: list[Section] = Field(min_length=1, max_length=MAX_SECTIONS)

    @field_validator("sections")
    @classmethod
    def _ids(cls, v):
        ids = [s.id for s in v]
        if len(ids) != len(set(ids)):
            raise ValueError("los ids de sección no se repiten")
        return v


def _explain(exc: ValidationError) -> str:
    out = []
    for e in exc.errors()[:4]:
        loc = ".".join(str(x) for x in e["loc"])
        why = {"missing": "falta", "extra_forbidden": "no existe en el esquema"}.get(e["type"], str(e["msg"]).removeprefix("Value error, "))
        out.append(f"{loc}: {why}" if loc else why)
    return "; ".join(out)


def _with_ids(sections: list) -> list:
    """Pone id a las secciones que no lo traen (el modelo no tiene por qué inventarlos)."""
    used = {s.get("id") for s in sections if isinstance(s, dict)}
    out, n = [], 0
    for s in sections:
        if isinstance(s, dict) and not s.get("id"):
            n += 1
            while f"s{n}" in used:
                n += 1
            used.add(f"s{n}")
            s = {**s, "id": f"s{n}"}
        out.append(s)
    return out


def parse_brief(d) -> Brief:
    if not isinstance(d, dict):
        raise BlueprintError("el brief es un objeto {title, goal, audience, points, sections}")
    try:
        return Brief.model_validate({**d, "sections": _with_ids(d["sections"])} if isinstance(d.get("sections"), list) else d)
    except ValidationError as exc:
        raise BlueprintError(_explain(exc)) from exc


def parse(d) -> Blueprint:
    if not isinstance(d, dict):
        raise BlueprintError("un Blueprint es un objeto {env_type, title, sections}")
    try:
        bp = Blueprint.model_validate({**d, "sections": _with_ids(d["sections"])} if isinstance(d.get("sections"), list) else d)
    except ValidationError as exc:
        raise BlueprintError(_explain(exc)) from exc
    if bp.env_type == "data":
        if not bp.source:
            raise BlueprintError("un panel de datos necesita «source»: el archivo del proyecto del que salen las cifras")
        mudas = [s.id for s in bp.sections if s.layout_id != "hero" and not s.sql]
        if mudas:
            raise BlueprintError(f"en Datos cada sección lleva su «sql» (falta en {', '.join(mudas[:4])}): ninguna cifra se escribe a mano")
    else:
        vacias = [s.id for s in bp.sections if (s.layout_id == "kpi_3col" and len(s.kpis) != 3) or (s.layout_id == "comparison_table" and not s.table)
                  or (s.layout_id == "data_story" and not s.chart)]
        if vacias:
            raise BlueprintError(f"faltan los datos de {', '.join(vacias[:4])}")
    return bp


# ── del brief al Blueprint sin modelo ─────────────────────────────────────────────────────────
def draft(env_type: str, brief: Brief, theme: str | None = None, brand: str | None = None) -> Blueprint:
    """Blueprint a partir de un brief. Con `sections` se respetan; sin ellas se reparten los puntos dados. NUNCA inventa datos: lo que no
    está en el brief no aparece (por eso no propone cifras, tablas ni citas)."""
    sections = [s.model_dump(exclude_defaults=True) for s in brief.sections]
    if not sections:
        sections = [{"id": "s1", "layout_id": "hero", "title": brief.title[:120], "subtitle": _cut(brief.goal, 200)}]
        pts = [_cut(p, 160) for p in brief.points]
        for i in range(0, len(pts), 6):
            grupo = pts[i:i + 6]
            n = len(sections) + 1
            if len(grupo) == 1:
                sections.append({"id": f"s{n}", "layout_id": "hero", "title": _cut(grupo[0], 120)})
            else:
                m = (len(grupo) + 1) // 2
                sections.append({"id": f"s{n}", "layout_id": "split_50_50", "title": _cut(brief.title, 120), "left": grupo[:m], "right": grupo[m:]})
    return parse({"env_type": env_type, "title": brief.title, "lang": brief.lang, "sections": sections, "source": brief.source,
                  **({"theme": theme} if theme else {}), **({"brand": brand} if brand else {})})


def _cut(t: str, n: int) -> str:
    t = " ".join(t.split())
    return t if len(t) <= n else t[:n - 1].rsplit(" ", 1)[0] + "…"


# ── reglas de DESIGN.md ───────────────────────────────────────────────────────────────────────
def visible_text(s: Section) -> list[str]:
    k = s.layout_id
    out = [s.title] if k != "quote_full" else []
    out += {"hero": [s.subtitle], "split_50_50": [s.left_title, *s.left, s.right_title, *s.right], "kpi_3col": [x for q in s.kpis for x in (q.value, q.label, q.delta)],
            "comparison_table": [], "timeline": [x for q in s.steps for x in (q.when, q.title, q.text)], "data_story": s.points, "quote_full": [s.quote, s.author], "cards": [x for q in s.cards for x in (q.title, q.text)],
            "agenda": s.points}[k]
    return [t for t in out if t]


def words(s: Section) -> int:
    return sum(len(re.findall(r"\w+", t)) for t in visible_text(s))


def whitespace(layout_id: str) -> float:
    """Parte de la superficie que la retícula deja libre, con los márgenes (la medida real, con texto, la da DesignGuard)."""
    used = sum(w * h for _, _, w, h in GRID[layout_id].values()) / 144
    return 1 - used * 0.9 * 0.82                             # la zona útil es el 90 % × 82 % del lienzo


def lint(bp: Blueprint) -> list[dict]:
    """Avisos (no bloquean): muros de texto, secciones repetidas, cifras sin fuente."""
    out = []
    for i, s in enumerate(bp.sections):
        n = words(s)
        if bp.env_type in ("slides", "design") and n > MAX_WORDS:
            out.append({"section": s.id, "rule": "words", "value": n, "max": MAX_WORDS, "message": f"{n} palabras a la vista: pasa parte a las notas (máximo {MAX_WORDS})"})
        if s.layout_id in ("kpi_3col", "data_story", "comparison_table") and not s.source and not s.sql:
            out.append({"section": s.id, "rule": "source", "message": "cifras sin fuente"})
        if i >= 2 and s.layout_id == bp.sections[i - 1].layout_id == bp.sections[i - 2].layout_id:
            out.append({"section": s.id, "rule": "rhythm", "message": "tres secciones seguidas con el mismo diseño"})
    return out


# ── cambiar de diseño sin perder el contenido ─────────────────────────────────────────────────
def _plain(s: Section) -> list[str]:
    """El contenido de una sección como frases sueltas, venga del diseño que venga."""
    out = [*s.left, *s.right, *s.points] + [f"{k.value} · {k.label}" for k in s.kpis] + [": ".join(x for x in (t.when, t.title) if x) + (f". {t.text}" if t.text else "") for t in s.steps]
    out += [f"{q.title}: {q.text}" if q.text else q.title for q in s.cards]
    if s.table:
        out += [" · ".join(c for c in r if c) for r in s.table.rows]
    if s.chart and not out:
        out += [f"{c}: {s.chart.series[0].values[i]:g}" for i, c in enumerate(s.chart.categories)]
    return [_cut(x, 160) for x in out if x] or ([s.quote[:160]] if s.quote else []) or ([_cut(s.subtitle, 160)] if s.subtitle else [])


def can_use(s: Section, layout_id: str) -> bool:
    try:
        relayout(s, layout_id)
        return True
    except BlueprintError:
        return False


def relayout(s: Section, layout_id: str) -> Section:
    """La misma sección con otro diseño. Los campos del diseño anterior se conservan en la sección, así que volver atrás no pierde nada. Lo
    que hace falta y se puede derivar se deriva (una tabla de dos columnas numéricas → gráfico); si exigiría inventar datos, error."""
    if layout_id not in LAYOUT_IDS:
        raise BlueprintError(f"diseño desconocido «{str(layout_id)[:30]}»")
    d = s.model_dump()
    d["layout_id"] = layout_id
    d["title"] = d["title"] or _cut(s.quote or s.subtitle, 120)
    pts = _plain(s)
    if layout_id == "split_50_50" and not (s.left and s.right):
        if len(pts) < 2:
            raise BlueprintError("hacen falta al menos dos puntos")
        pts = pts[:12]
        m = (len(pts) + 1) // 2
        d["left"], d["right"] = pts[:m], pts[m:]
    elif layout_id == "timeline" and len(s.steps) < 2:
        if len(pts) < 2:
            raise BlueprintError("hacen falta al menos dos pasos")
        d["steps"] = [{"when": str(i), "title": _cut(p, 80), "text": p if len(p) > 80 else ""} for i, p in enumerate(pts[:6], 1)]
    elif layout_id == "cards" and len(s.cards) < 2:
        if len(pts) < 2:
            raise BlueprintError("hacen falta al menos dos puntos")
        d["cards"] = [{"title": _cut(a, 60), "text": _cut(b, 160)} if b else {"title": _cut(p, 60), "text": p if len(p) > 60 else ""}
                      for p in pts[:6] for a, _, b in [p.partition(": ")]]
    elif layout_id == "agenda" and len(s.points) < 2:
        if len(pts) < 2:
            raise BlueprintError("hacen falta al menos dos puntos")
        d["points"] = pts[:8]
    elif layout_id == "quote_full" and not s.quote:
        d["quote"] = _cut(s.subtitle or (pts[0] if pts else s.title), 300)
    elif layout_id == "kpi_3col" and len(s.kpis) != 3 and not s.sql:
        pares = []
        if s.chart:
            pares = [{"value": f"{v:g}", "label": c} for c, v in zip(s.chart.categories, s.chart.series[0].values, strict=True)]
        elif s.table and len(s.table.header) >= 2:
            pares = [{"value": r[1][:24], "label": r[0]} for r in s.table.rows if r[0] and r[1]]
        if len(pares) < 3:
            raise BlueprintError("hacen falta tres cifras")
        d["kpis"] = pares[:3]
    elif layout_id == "comparison_table" and not s.table and not s.sql:
        if s.chart:
            d["table"] = {"header": ["", *[x.name for x in s.chart.series]][:8], "rows": [[c, *[f"{x.values[i]:g}" for x in s.chart.series]] for i, c in enumerate(s.chart.categories[:12])]}
        elif s.kpis:
            d["table"] = {"header": ["", ""], "rows": [[k.label, k.value] for k in s.kpis]}
        elif s.left and s.right and len(s.left) == len(s.right) and all(len(x) <= 80 for x in (*s.left, *s.right)):
            d["table"] = {"header": ["", ""], "rows": [list(r) for r in zip(s.left, s.right, strict=True)]}
        else:
            raise BlueprintError("hacen falta datos en filas y columnas")
    elif layout_id == "data_story" and not s.chart and not s.sql:
        series = _numeric(s)
        if not series:
            raise BlueprintError("hacen falta cifras para dibujar un gráfico")
        d["chart"] = series
    try:
        return Section.model_validate(d)
    except ValidationError as exc:
        raise BlueprintError(_explain(exc)) from exc


def number(t: str) -> float | None:
    """«131.500 €», «12,5 %» o «1,234.5» → número. None si no es SOLO una cifra con su unidad."""
    m = re.fullmatch(r"\s*[^\d\s+\-−.,]{0,3}\s*([+\-−]?)(\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:[.,]\d+)?|\d[\d.,]*)\s*[^\d]{0,12}", str(t))
    if not m:
        return None
    n = re.sub(r"[\s\u00a0\u202f]", "", m.group(2)).rstrip(".,")
    a, b = n.rfind(","), n.rfind(".")
    if a >= 0 and b >= 0:
        n = n.replace("." if a > b else ",", "").replace(",", ".")
    elif a >= 0 or b >= 0:
        sep = "," if a >= 0 else "."
        parts = n.split(sep)
        n = "".join(parts) if len(parts) > 2 or (len(parts[1]) == 3 and parts[0] != "0") else ".".join(parts)
    return float(n) * (-1 if m.group(1) in ("-", "−") else 1)


def _numeric(s: Section) -> dict | None:
    if s.table:
        rows = s.table.rows
        cols = [j for j in range(1, len(s.table.header)) if all(number(r[j]) is not None for r in rows)][:5]
        if cols:
            return {"kind": "bar", "categories": [r[0][:60] for r in rows], "series": [{"name": s.table.header[j][:60] or f"Serie {k}", "values": [number(r[j]) for r in rows]} for k, j in enumerate(cols, 1)]}
    if len(s.kpis) == 3 and all(number(k.value) is not None for k in s.kpis):
        return {"kind": "bar", "categories": [k.label[:60] for k in s.kpis], "series": [{"name": s.title[:60] or "Valor", "values": [number(k.value) for k in s.kpis]}]}
    return None


def json_schema() -> dict:
    """Esquema JSON de una sección, para pedir salida estructurada al modelo local."""
    return Section.model_json_schema()
