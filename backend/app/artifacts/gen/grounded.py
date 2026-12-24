"""grounded.py — un entregable hecho «solo con mis fuentes». `environments/file_slicer` elige qué partes de los archivos lee el modelo y
`environments/source_ground` comprueba y pone cada cita; aquí se recorre la pieza: diapositivas (la cita va al pie y el detalle a las notas),
documentos (al final de cada frase) y hojas (una pestaña «Fuentes» que dice de qué celda sale cada valor)."""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path

from app.artifacts.gen.base import Built, GenError, Job, Retry, data_block, one_line, parse_json
from app.environments import file_slicer as F
from app.environments import source_ground as G

KINDS = ("docs", "slides", "sheet")
MAX_FIX = 24
SOURCES = {"es": ("Fuente", "Fuentes"), "ca": ("Font", "Fonts"), "en": ("Source", "Sources"), "de": ("Quelle", "Quellen"), "fr": ("Source", "Sources"), "zh": ("来源", "来源")}


def read(files: list[tuple[str, bytes]]) -> list[F.Slice]:
    try:
        return [s for name, data in files for s in F.read(name, data)]
    except F.SliceError as exc:
        raise GenError("bad_file", str(exc)) from exc


def compute(files: list[tuple[str, bytes]], slices: list[F.Slice], tmp: Path) -> list[tuple[str, float]]:
    """Totales y medias de las tablas, calculados con el mismo motor de solo lectura que los paneles de datos."""
    from app.artifacts.gen.service import probe
    nombres = {}
    for i, (name, data) in enumerate(files):
        if F._ext(name) in (".csv", ".tsv", ".xlsx"):                             # noqa: SLF001
            nombres[F.clean_name(name)] = f"f{i}{F._ext(name)}"                    # noqa: SLF001
            (tmp / nombres[F.clean_name(name)]).write_bytes(data)

    def query(clave: str, sql: str) -> dict:
        archivo, _, hoja = clave.partition("!")
        if archivo not in nombres:
            raise ValueError(archivo)
        return probe(tmp, nombres[archivo], hoja or None)(sql)
    return G.compute(slices, query if nombres else None)


def prepare(job: Job, slices: list[F.Slice], computed: list[tuple[str, float]], strict: bool) -> G.Sources | None:
    """Deja en el encargo lo que hace falta de los archivos. En modo estricto, también la norma de las citas y el índice con el que se comprueban."""
    calc = G.render_computed(computed) if strict else ""
    libre = max(2000, job.limit - 4600 - len(job.context) - len(calc))
    job.context = "\n\n".join(x for x in (job.context, calc, F.render(F.select(slices, job.ask, libre), slices)) if x)
    if not strict:
        return None
    job.extra["rule"] = G.RULE
    return G.Sources(slices, computed, given=job.ask)


# ── recorrer la pieza ──
class _Pass:
    def __init__(self, src: G.Sources, fixes: dict[str, str], lang: str):
        self.src, self.fixes, self.lang, self.rep = src, fixes, lang, G.Report()

    def text(self, t: str, *, inline: bool, context: str = "") -> str:
        return G.cite_text(str(t or ""), self.src, self.rep, inline=inline, context=context, fixes=self.fixes)

    def refs(self, t: str, context: str = "") -> list[str] | None:
        """Citas de un dato suelto (una cifra, una celda). None si no está en las fuentes."""
        citas, motivo = G.check(t, self.src, context)
        if motivo:
            self.rep.dropped.append(G.CITE.sub("", t).strip())
            self.rep.why.append(motivo)
            return None
        self.rep.cited += bool(citas)
        self.rep.refs += [c for c in citas if c not in self.rep.refs]
        return citas

    def series(self, ch: dict) -> list[str] | None:
        """Un gráfico entero: todos sus valores tienen que estar. Un gráfico con un punto inventado miente."""
        out: list[str] = []
        for s in ch.get("series") or []:
            for c, v in zip(ch.get("categories") or [], s.get("values") or [], strict=False):
                r = self.src.where({float(v)}, 0.5 if float(v) == int(v) and abs(v) >= 100 else 0.005, frozenset(F.words(f"{c} {s.get('name')}")))
                if r is None:
                    self.rep.dropped.append(f"{s.get('name')} · {c}: {v}")
                    self.rep.why.append("no está en los archivos")
                    return None
                out.append(r)
        self.rep.cited += 1
        out = list(dict.fromkeys(out))
        self.rep.refs += [c for c in out if c not in self.rep.refs]
        return out


def _pie(refs: list[str], lang: str, n: int = 200) -> str:
    una, varias = SOURCES.get(lang, SOURCES["en"])
    out = (una if len(refs) == 1 else varias) + ": "
    for i, r in enumerate(refs):
        if len(out) + len(r) + 3 > n - 6:
            return out.rstrip() + f" +{len(refs) - i}"
        out += f"[{r}] "
    return out.rstrip()


def _slide(s: dict, p: _Pass) -> dict | None:
    lay = s["layout"]
    if lay in ("agenda", "image"):
        return s
    s = copy.deepcopy(s)
    suyas: list[str] = []

    def linea(t: str, ctx: str = "") -> str:
        previas = p.rep.refs
        p.rep.refs = []
        out = p.text(t, inline=False, context=ctx)
        suyas.extend(r for r in p.rep.refs if r not in suyas)
        p.rep.refs = previas + [r for r in p.rep.refs if r not in previas]
        return out.replace("\n", " ")

    def dato(t: str, ctx: str = "") -> bool:
        r = p.refs(t, ctx)
        suyas.extend(x for x in r or [] if x not in suyas)
        return r is not None
    titulo = s.get("title", "")
    vacia = lay not in ("title", "section")
    for k in ("bullets", "left", "right"):
        if k in s:
            s[k] = [x for x in (linea(b, titulo) for b in s[k]) if x]
    if "cards" in s:
        s["cards"] = [c for c in s["cards"] if not c.get("text") or linea(f"{c['title']}: {c['text']}", titulo)]
    if "steps" in s:
        s["steps"] = [c for c in s["steps"] if linea(" ".join(str(c.get(k) or "") for k in ("when", "title", "text")), titulo)]
    if "kpis" in s:
        s["kpis"] = [k for k in s["kpis"] if dato(f"{k['value']} {k['label']}", titulo)]
        for k in s["kpis"]:
            if k.get("delta") and G.numbers(k["delta"]) and not dato(f"{k['delta']} {k['label']}", titulo):
                k.pop("delta")
    if "table" in s:
        cab = s["table"].get("header") or []
        s["table"]["rows"] = [r for r in s["table"].get("rows") or [] if all(not G.numbers(c) or dato(c, f"{' '.join(r)} {cab[i] if i < len(cab) else ''}") for i, c in enumerate(r))]
    if "chart" in s:
        r = p.series(s["chart"])
        if r is None:
            s.pop("chart")
        else:
            suyas.extend(x for x in r if x not in suyas)
    if "quote" in s and not linea(s["quote"]):
        return None
    if G.numbers(titulo) and p.refs(titulo) is None:
        cand = next(iter([*s.get("bullets", []), *(c["title"] for c in s.get("cards", []))]), "")
        s["title"] = one_line(cand, 90) or re.sub(r"\s*\d[\d.,]*\s*%?", "", titulo).strip() or titulo
    if s.get("subtitle"):
        s["subtitle"] = linea(s["subtitle"], titulo) if G.numbers(s["subtitle"]) else s["subtitle"]
    if vacia and not any(s.get(k) for k in ("bullets", "left", "right", "cards", "steps", "kpis", "chart", "quote")) and not (s.get("table") or {}).get("rows"):
        return None
    if lay == "chart" and "chart" not in s or lay == "table" and not s["table"]["rows"] or lay == "kpi" and len(s["kpis"]) < 2 or lay == "cards" and len(s["cards"]) < 2 or lay == "two_columns" and not (s.get("left") and s.get("right")):
        puntos = [*s.get("bullets", []), *(f"{k['label']}: {k['value']}" for k in s.get("kpis", [])), *(f"{c['title']}: {c.get('text', '')}".rstrip(": ") for c in s.get("cards", [])), *s.get("left", []), *s.get("right", [])]
        if not puntos:
            return None
        s = {k: v for k, v in s.items() if k in ("id", "title", "notes", "image", "image_ref")} | {"layout": "bullets", "bullets": [one_line(x, 160) for x in puntos[:8]]}
    if s.get("notes"):
        s["notes"] = p.text(s["notes"], inline=True, context=titulo)[:2000]
        if not s["notes"]:
            s.pop("notes")
    s.pop("source", None)
    if suyas:
        s["source"] = _pie(suyas, p.lang)
        if "+" in s["source"][-4:]:
            s["notes"] = (s.get("notes", "") + "\n" + " ".join(f"[{r}]" for r in suyas)).strip()[:2000]
    return s


def _slides(c: dict, p: _Pass) -> dict:
    from app.artifacts.gen.deep import agenda_points
    sl = [x for x in (_slide(s, p) for s in c["slides"]) if x is not None]
    sl = [s for i, s in enumerate(sl) if not (s["layout"] == "section" and (i + 1 == len(sl) or sl[i + 1]["layout"] == "section"))]      # un separador sin nada detrás sobra
    sl = [{**s, "bullets": pts} if s["layout"] == "agenda" and len(pts := agenda_points(sl)) > 1 else s for s in sl]
    return {**c, "slides": sl}


def _docs(c: dict, p: _Pass) -> dict:
    from app.artifacts.gen.deep import _REVISA
    out: list[dict] = []
    titulo = ""

    def fuentes(refs: list[str]) -> None:
        if refs:
            out.append({"type": "paragraph", "text": f"{SOURCES.get(p.lang, SOURCES['en'])[len(refs) > 1]}: " + " ".join(f"[{r}]" for r in refs[:12]) + (f" +{len(refs) - 12}" if len(refs) > 12 else "")})
    for b in c["blocks"]:
        b, t = copy.deepcopy(b), b["type"]
        if t == "heading":
            titulo = b.get("text", "")
        elif t in ("paragraph", "callout", "footnote"):
            if b.get("text") in _REVISA.values():
                continue
            if re.fullmatch(rf"(?:{'|'.join(x for v in SOURCES.values() for x in v)}):(?: \[[^\]]+\])+(?: \+\d+)?", b.get("text", "")):         # la segunda pasada no duplica las fuentes ya puestas
                continue
            b["text"] = p.text(b.get("text", ""), inline=True, context=titulo)
            if not b["text"]:
                continue
        elif t == "list":
            its = []
            for it in b.get("items") or []:
                v = p.text(it if isinstance(it, str) else it.get("text", ""), inline=True, context=titulo)
                if v:
                    its.append(v if isinstance(it, str) else {**it, "text": v})
            if not its:
                continue
            b["items"] = its
        elif t == "table":
            cab, filas, refs = b.get("header") or [], [], []
            for r in b.get("rows") or []:
                malas = False
                for i, x in enumerate(r):
                    if x is None or not G.numbers(str(x)):
                        continue
                    rr = p.refs(str(x), f"{' '.join(str(y) for y in r if isinstance(y, str))} {cab[i] if i < len(cab) else ''} {titulo}")
                    malas = malas or rr is None
                    refs += [y for y in rr or [] if y not in refs]
                if not malas:
                    filas.append(r)
            if not filas:
                continue
            b["rows"] = filas
            out.append(b)
            fuentes(refs)
            continue
        elif t == "chart":
            rs = p.series(b.get("chart") or {})
            if rs is None:
                continue
            out.append(b)
            fuentes(rs)
            continue
        out.append(b)
    limpio = [b for i, b in enumerate(out) if not (b["type"] == "heading" and (i + 1 == len(out) or (out[i + 1]["type"] == "heading" and out[i + 1].get("level", 1) <= b.get("level", 1))))]
    return {**c, "blocks": limpio}


def _sheet(c: dict, p: _Pass) -> dict:
    """Cada número escrito a mano se comprueba; las fórmulas no hacen falta: salen de esas celdas."""
    c = copy.deepcopy(c)
    if "sheets" not in c:
        c = {"version": 2, "sheets": [{"name": "Hoja1", "columns": c["columns"], "rows": c["rows"]}], "active": 0}
    nombre = SOURCES.get(p.lang, SOURCES["es"])[1]
    c["sheets"] = [s for s in c["sheets"] if s["name"] != nombre] or c["sheets"]
    filas: list[list] = []
    for s in c["sheets"]:
        cab = s["rows"][0] if s["rows"] else []
        for r, fila in enumerate(s["rows"]):
            for j, v in enumerate(fila):
                if isinstance(v, bool) or not isinstance(v, (int, float)):
                    continue
                ctx = " ".join(str(x) for x in fila if isinstance(x, str)) + " " + str(cab[j] if j < len(cab) else "")
                ref = p.src.where({float(v)}, 0.005, frozenset(F.words(ctx)))
                if ref is None and round(float(v), 6) not in p.src.given:
                    p.rep.dropped.append(f"{s['name']}!{F.col(j)}{r + 1}: {v}")
                    p.rep.why.append("no está en los archivos")
                    fila[j] = ""
                elif ref:
                    p.rep.cited += 1
                    p.rep.refs += [ref] if ref not in p.rep.refs else []
                    filas.append([f"{s['name']}!{F.col(j)}{r + 1}", v, f"[{ref}]"])
    if filas and len(c["sheets"]) < 20:
        c["sheets"].append({"name": nombre, "columns": 3, "header_rows": 1, "freeze": {"rows": 1, "cols": 0}, "rows": [["Celda", "Valor", SOURCES.get(p.lang, SOURCES["es"])[0]], *filas[:900]]})
    return c


_POR = {"slides": _slides, "docs": _docs, "sheet": _sheet}


async def _repara(job: Job, src: G.Sources, malas: list[tuple[str, str]], call) -> dict[str, str]:
    """Una oportunidad para lo que no tiene respaldo: se devuelve al modelo con el motivo y los trozos que más se parecen."""
    from app.artifacts.gen import _system
    malas = malas[:MAX_FIX]
    trozos = F.render(F.select(src.slices, " ".join(f for f, _ in malas), max(3000, job.limit // 2)))
    orden = (G.RULE + "\nEstas frases no tienen respaldo en los archivos. Reescribe cada una con lo que sí dicen y su cita; si los archivos no hablan de eso, déjala vacía.\n"
             + "\n".join(f"t{i}. {f} ({w})" for i, (f, w) in enumerate(malas, 1)) + "\nDevuelve JSON con t1 a t" + str(len(malas)) + ".\n" + data_block(trozos))
    ks = [f"t{i}" for i in range(1, len(malas) + 1)]
    r = await call([{"role": "system", "content": _system()}, {"role": "user", "content": orden}], min(5000, 300 + 90 * len(malas)), {"type": "object", "properties": {k: {"type": "string"} for k in ks}, "required": ks}, 0.2)
    try:
        d = parse_json(r["text"])
    except Retry:
        return {}
    return {f: " ".join(d[k].split()) for k, (f, _) in zip(ks, malas, strict=True) if isinstance(d.get(k), str) and d[k].strip()}


async def enforce(job: Job, built: Built, src: G.Sources, call=None) -> G.Report:
    """Pone las citas y quita lo que no las tiene. Con `call`, antes intenta arreglarlo. GenError si no queda nada."""
    lang = str(built.content.get("lang") or "es")[:2]
    p = _Pass(src, {}, lang)
    nuevo = _POR[job.kind](built.content, p)
    if p.rep.dropped and call is not None:
        fixes = await _repara(job, src, list(zip(p.rep.dropped, p.rep.why, strict=True)), call)
        if fixes:
            p = _Pass(src, fixes, lang)
            nuevo = _POR[job.kind](built.content, p)
    if not p.rep.cited or (job.kind == "docs" and not nuevo["blocks"]) or (job.kind == "slides" and len(nuevo["slides"]) < 2):
        raise GenError("ungrounded", p.rep.dropped[0][:200] if p.rep.dropped else "")
    built.content = nuevo
    return p.rep


def notes(rep: G.Report) -> list[dict]:
    out = [{"code": "grounded", "n": len(rep.refs)}]
    if rep.dropped:
        out.append({"code": "grounded_dropped", "n": len(rep.dropped), "detail": json.dumps(rep.dropped[0][:120], ensure_ascii=False)[1:-1]})
    return out
