"""file_slicer.py — de un archivo entero, solo las partes que hacen falta: páginas de un PDF, pestañas y rangos de un Excel, apartados de un Word.

Volcar un libro de 14 pestañas o un informe de 200 páginas en el contexto de un modelo local lo desborda y además lo confunde. Aquí cada archivo
se parte en trozos con su dirección exacta (`informe.pdf p.12`, `ventas.xlsx!Enero!A2:F41`), se puntúan contra lo que se pide y entra lo que
importa, dentro de un presupuesto. Lo que queda fuera se dice, para que el modelo no crea que no existe. La dirección es también la cita que
exige `source_ground`. El contenido es DATO no fiable: aquí no se interpreta ni se ejecuta nada (las macros y las fórmulas no se evalúan)."""
from __future__ import annotations

import csv
import io
import math
import re
import unicodedata
import zipfile
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

MAX_FILE = 10 * 1024 * 1024                          # el cuerpo de una petición admite 15 MB y el archivo viaja en base64
MAX_UNZIPPED = 300 * 1024 * 1024
MAX_PAGES, MAX_SECTIONS = 400, 600
MAX_CELLS, MAX_COLS = 200_000, 60
ROWS_PER_SLICE = 40
SECTION_CHARS = 3500
OFFICE = (".xlsx", ".xlsm", ".docx", ".pptx")
BINARY = (".pdf", *OFFICE)
TEXT = (".csv", ".tsv", ".txt", ".md", ".markdown", ".json", ".jsonl", ".html", ".htm")


class SliceError(ValueError):
    pass


@dataclass
class Slice:
    ref: str                                          # la cita: «ventas.xlsx!Enero!A2:F41», «informe.pdf p.12», «acta.docx §3»
    file: str
    part: str                                         # pestaña, página o apartado, como lo lee una persona
    text: str
    n: int = 0                                        # página, apartado o número de pestaña (desde 1)
    sheet: str = ""
    cells: dict[str, object] = field(default_factory=dict)      # dirección → valor
    head: bool = False                                # primer trozo de su pestaña o archivo: lleva la cabecera


def clean_name(name: str) -> str:
    """El nombre del archivo tal y como irá en las citas: sin ruta ni corchetes."""
    n = re.sub(r"\s+(?=\.\w+$)", "", " ".join(re.sub(r"[\[\]!]+", " ", str(name or "").replace("\\", "/").rsplit("/", 1)[-1]).split()))
    return n[-80:] or "archivo"


def col(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def _fold(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", str(t).casefold()) if unicodedata.category(c) != "Mn")


def _ext(name: str) -> str:
    m = re.search(r"\.[a-z0-9]{1,8}$", name.lower())
    return m.group(0) if m else ""


# ── abrir ─────────────────────────────────────────────────────────────────────────────────────
def _check_zip(data: bytes) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if sum(i.file_size for i in z.infolist()) > MAX_UNZIPPED:
                raise SliceError("el archivo ocupa demasiado una vez descomprimido")
    except zipfile.BadZipFile as exc:
        raise SliceError("el archivo está dañado o protegido con contraseña") from exc


def read(name: str, data: bytes) -> list[Slice]:
    """Todos los trozos de un archivo, en su orden. SliceError con un motivo que se le puede enseñar a la persona."""
    name, ext = clean_name(name), _ext(name)
    if not data:
        raise SliceError("el archivo está vacío")
    if len(data) > MAX_FILE:
        raise SliceError(f"el archivo pesa más de {MAX_FILE // 1024 // 1024} MB")
    if ext in OFFICE:
        _check_zip(data)
    fn: Callable[[str, bytes], list[Slice]] | None = {".pdf": _pdf, ".xlsx": _xlsx, ".xlsm": _xlsx, ".docx": _docx, ".pptx": _pptx, ".csv": _csv, ".tsv": _csv}.get(ext)
    if fn is None and ext not in TEXT:
        raise SliceError(f"no se puede leer un archivo «{ext or name}»")
    try:
        out = (fn or _text)(name, data)
    except SliceError:
        raise
    except Exception as exc:                                       # noqa: BLE001 — un archivo roto no puede tumbar la petición
        raise SliceError(f"no se pudo leer «{name}» ({type(exc).__name__})") from exc
    if not out:
        raise SliceError(f"«{name}» no tiene texto que leer" + (": parece un PDF escaneado" if ext == ".pdf" else ""))
    return out


def _pdf(name: str, data: bytes) -> list[Slice]:
    from pypdf import PdfReader
    r = PdfReader(io.BytesIO(data))
    if r.is_encrypted and not r.decrypt(""):
        raise SliceError(f"«{name}» está protegido con contraseña")
    out = []
    for i, p in enumerate(r.pages[:MAX_PAGES], 1):
        t = re.sub(r"[ \t]+", " ", p.extract_text() or "").strip()
        if t:
            out.append(Slice(f"{name} p.{i}", name, f"p. {i}", t, n=i, head=not out))
    return out


def _value(v) -> object:
    if v is None or isinstance(v, (bool, int, float)):
        return "" if v is None else v
    if hasattr(v, "isoformat"):
        s = v.isoformat()
        return s[:10] if s.endswith("T00:00:00") else s
    return " ".join(str(v).split())[:300]


def _shown(v) -> str:
    if isinstance(v, float):
        return f"{v:.6g}" if abs(v) < 1e6 else f"{v:.2f}".rstrip("0").rstrip(".")
    return str(v).replace("|", "/")


def table_slices(name: str, sheet: str, rows: list[list], n: int = 1) -> list[Slice]:
    """Una tabla en tramos de filas. Cada uno repite la cabecera y dice la letra de cada columna: la dirección de una celda se puede leer."""
    rows = [[_value(v) for v in r[:MAX_COLS]] for r in rows]
    while rows and not any(x != "" for x in rows[-1]):
        rows.pop()
    if not rows:
        return []
    ancho = max((max((i for i, x in enumerate(r) if x != ""), default=-1) for r in rows), default=-1) + 1
    cab = next((i for i, r in enumerate(rows[:10]) if sum(x != "" for x in r) >= max(1, ancho // 2)), 0)
    letras = [col(i) for i in range(ancho)]
    pre, out = f"{name}!{sheet}!" if sheet else f"{name}!", []
    titulos = " | ".join(["fila", *(f"{c} {_shown(x)}".strip() for c, x in zip(letras, rows[cab] + [""] * ancho, strict=False))])
    for a in range(0, len(rows), ROWS_PER_SLICE):
        tramo = [(k, r) for k, r in enumerate(rows[a:a + ROWS_PER_SLICE], a) if any(x != "" for x in r)]
        if not tramo:
            continue
        cells = {f"{letras[j]}{k + 1}": v for k, r in tramo for j, v in enumerate(r[:ancho]) if v != ""}
        cuerpo = "\n".join(f"{k + 1} | " + " | ".join(_shown(x) for x in (r + [""] * ancho)[:ancho]) for k, r in tramo if k != cab)
        out.append(Slice(f"{pre}A{tramo[0][0] + 1}:{letras[-1]}{tramo[-1][0] + 1}", name, sheet or name, f"{titulos}\n{cuerpo}".strip(), n=n, sheet=sheet, cells=cells, head=not out))
    return out


def _xlsx(name: str, data: bytes) -> list[Slice]:
    from openpyxl import load_workbook
    wb, out, total = load_workbook(io.BytesIO(data), read_only=True, data_only=True), [], 0
    try:
        for n, ws in enumerate(wb.worksheets, 1):
            rows = []
            for r in ws.iter_rows(values_only=True, max_col=MAX_COLS):
                rows.append(list(r))
                total += len(r)
                if total > MAX_CELLS:
                    break
            out += table_slices(name, clean_name(ws.title), rows, n)
            if total > MAX_CELLS:
                break
    finally:
        wb.close()
    return out


def decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def _number(t: str):
    """El texto de un CSV como número si lo es sin duda: «1200.5», «1200,5», «-3»."""
    if re.fullmatch(r"-?(?:0|[1-9]\d{0,14})(?:\.\d+)?", t):
        return float(t) if "." in t else int(t)
    if re.fullmatch(r"-?(?:0|[1-9]\d{0,14}),\d{1,2}", t):
        return float(t.replace(",", "."))
    return t


def _csv(name: str, data: bytes) -> list[Slice]:
    t = decode(data)
    try:
        dialecto: object = csv.Sniffer().sniff(t[:8000], delimiters=",;\t|")
    except csv.Error:
        dialecto = csv.excel_tab if name.lower().endswith(".tsv") else csv.excel
    rows = []
    for r in csv.reader(io.StringIO(t), dialecto):                    # type: ignore[arg-type]
        rows.append([_number(x.strip()) for x in r])
        if len(rows) * max(1, len(r)) > MAX_CELLS:
            break
    return table_slices(name, "", rows)


def _sections(name: str, parts: list[tuple[str, list[str]]]) -> list[Slice]:
    out: list[Slice] = []
    for titulo, parrafos in parts[:MAX_SECTIONS]:
        t = "\n".join(p for p in parrafos if p.strip()).strip()
        if not t and not titulo:
            continue
        n = len(out) + 1
        out.append(Slice(f"{name} §{n}", name, titulo or f"§{n}", f"{titulo}\n{t}".strip() if titulo else t, n=n, head=n == 1))
    return out


def _cut(parts: list[tuple[str, list[str]]]) -> list[tuple[str, list[str]]]:
    """Un apartado largo se parte por párrafos: así se puede elegir solo el trozo que hace falta."""
    out = []
    for titulo, ps in parts:
        trozo: list[str] = []
        for p in (x[i:i + SECTION_CHARS] for x in ps for i in range(0, max(1, len(x)), SECTION_CHARS)):
            if trozo and sum(map(len, trozo)) + len(p) > SECTION_CHARS:
                out.append((titulo, trozo))
                trozo = []
            trozo.append(p)
        out.append((titulo, trozo))
    return out


def _docx(name: str, data: bytes) -> list[Slice]:
    from docx import Document
    from docx.table import Table
    d = Document(io.BytesIO(data))
    parts: list[tuple[str, list[str]]] = [("", [])]
    for it in d.iter_inner_content():
        if isinstance(it, Table):
            parts[-1][1].append("\n".join(" | ".join(" ".join(c.text.split()) for c in r.cells) for r in it.rows))
            continue
        t = it.text.strip()
        estilo = _fold(it.style.name if it.style is not None else "")
        if t and re.match(r"(?:heading|title|titulo|titre|uberschrift|encabezado)\b", estilo):
            parts.append((t[:200], []))
        elif t:
            parts[-1][1].append(t)
    return _sections(name, _cut([p for p in parts if p[0] or p[1]]))


def _pptx(name: str, data: bytes) -> list[Slice]:
    from pptx import Presentation
    out = []
    for i, s in enumerate(Presentation(io.BytesIO(data)).slides, 1):
        t = [sh.text_frame.text for sh in s.shapes if sh.has_text_frame]
        t += [" | ".join(c.text for c in r.cells) for sh in s.shapes if getattr(sh, "has_table", False) and sh.has_table for r in sh.table.rows]
        if s.has_notes_slide and s.notes_slide.notes_text_frame is not None:
            t.append(s.notes_slide.notes_text_frame.text)
        t = [x.strip() for x in t if x.strip()]
        if t:
            out.append(Slice(f"{name} p.{i}", name, t[0].split("\n")[0][:120], "\n".join(t), n=i, head=not out))
    return out


def _text(name: str, data: bytes) -> list[Slice]:
    t, ext = decode(data).replace("\r\n", "\n"), _ext(name)
    if ext in (".html", ".htm"):
        import html
        t = html.unescape(re.sub(r"(?s)<[^>]+>", "\n", re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", t)))
        t = re.sub(r"\n\s*\n+", "\n\n", t)
    parts: list[tuple[str, list[str]]] = [("", [])]
    for bloque in re.split(r"\n{2,}", t):
        m = re.match(r"#{1,6}\s+(.+?)\s*#*(?:\n|$)", bloque) if ext in (".md", ".markdown") else None
        if m:
            parts.append((m.group(1)[:200], [bloque[m.end():].strip()]))
        elif bloque.strip():
            parts[-1][1].append(bloque.strip())
    return _sections(name, _cut([p for p in parts if p[0] or p[1]]))


# ── elegir ────────────────────────────────────────────────────────────────────────────────────
_VACIAS = {"para", "como", "este", "esta", "todo", "toda", "sobre", "desde", "hasta", "entre", "haz", "hazme", "crea", "create", "make", "with", "from", "that", "this", "about", "una", "uno", "los", "las", "del", "que", "con",
           "por", "the", "and", "for", "les", "des", "und", "der", "die", "das", "presentacion", "presentation", "documento", "document", "informe", "report", "archivo", "file", "datos", "data", "mis", "fuentes"}


def words(t: str) -> list[str]:
    ws = re.findall(r"[a-z0-9]{3,}|[\u4e00-\u9fff]", _fold(t))
    return [w[:-1] if len(w) > 4 and w.endswith("s") else w for w in ws if w not in _VACIAS]


_PAGINA = re.compile(r"(?<!\w)(?:p[aá]gin\w*|pages?|seiten?|p\.|diapositivas?|slides?|folien?|第)\s*(\d{1,4})(?:\s*(?:-|–|a|al|to|bis|à|i|y|and|und|et)\s*(\d{1,4}))?", re.I)
_RANGO = re.compile(r"(?<![\w.])([A-Z]{1,2})(\d{1,5})(?::([A-Z]{1,2})(\d{1,5}))?(?!\w)")


def _num_col(c: str) -> int:
    n = 0
    for x in c:
        n = n * 26 + ord(x) - 64
    return n


def pinned(slices: list[Slice], ask: str) -> set[int]:
    """Lo que la persona nombra a la letra: «página 12», «la pestaña Enero», «B2:D9». Entra siempre."""
    out: set[int] = set()
    f = _fold(ask)
    for m in _PAGINA.finditer(ask):
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        out |= {i for i, s in enumerate(slices) if not s.cells and " p." in s.ref and a <= s.n <= min(b, a + 60)}
    marcadas = {s.sheet for s in slices if s.sheet and re.search(rf"(?<!\w){re.escape(_fold(s.sheet))}(?!\w)", f)}
    out |= {i for i, s in enumerate(slices) if s.sheet in marcadas and s.sheet}
    for m in _RANGO.finditer(ask):
        f1, f2 = int(m.group(2)), int(m.group(4) or m.group(2))
        for i, s in enumerate(slices):
            if s.cells and (not marcadas or s.sheet in marcadas) and (r := re.search(r"!([A-Z]+)(\d+):([A-Z]+)(\d+)$", s.ref)):
                if int(r.group(2)) <= max(f1, f2) and int(r.group(4)) >= min(f1, f2) and _num_col(m.group(1)) <= _num_col(r.group(3)):
                    out.add(i)
    return out


def score(slices: list[Slice], ask: str) -> list[float]:
    """BM25 corto: cuántas palabras de la petición lleva cada trozo, pesando más las que son raras en el conjunto. El título cuenta triple."""
    q = set(words(ask))
    docs = [Counter(words(s.text)) + Counter({w: 3 for w in words(s.part + " " + s.file)}) for s in slices]
    if not q or not docs:
        return [0.0] * len(slices)
    largo = [sum(d.values()) or 1 for d in docs]
    media = sum(largo) / len(largo)
    df = {w: sum(w in d for d in docs) for w in q}
    return [sum(math.log(1 + (len(docs) - df[w] + 0.5) / (df[w] + 0.5)) * d[w] * 2.2 / (d[w] + 1.2 * (0.25 + 0.75 * n / media)) for w in q if d[w])
            for d, n in zip(docs, largo, strict=True)]


def select(slices: list[Slice], ask: str, budget: int) -> list[Slice]:
    """Lo que entra en `budget` caracteres: lo nombrado, la cabecera de cada pestaña o archivo y lo más parecido a lo que se pide; en su orden original."""
    coste = [len(s.text) + len(s.ref) + 12 for s in slices]
    if sum(coste) <= budget:
        return list(slices)
    fijos, notas = pinned(slices, ask), score(slices, ask)
    primeros = {i for i, s in enumerate(slices) if s.head}
    orden = sorted(range(len(slices)), key=lambda i: (i not in fijos, -(notas[i] + (0.4 if i in primeros else 0)), i))
    dentro: set[int] = set()
    libre = budget
    por_archivo = {f: max((i for i in range(len(slices)) if slices[i].file == f), key=lambda i: (i in fijos, notas[i], i in primeros, -i)) for f in dict.fromkeys(s.file for s in slices)}
    for i in [*[i for i in orden if i in fijos], *por_archivo.values(), *orden]:       # ningún archivo se queda sin representar
        if i not in dentro and coste[i] <= libre:
            dentro.add(i)
            libre -= coste[i]
    if not dentro and slices:                                        # ni el mejor cabe entero: se recorta antes que no dar nada
        s = slices[orden[0]]
        return [Slice(**{**s.__dict__, "text": s.text[:max(200, budget - len(s.ref) - 12)]})]
    return [slices[i] for i in sorted(dentro)]


def outline(slices: list[Slice]) -> list[dict]:
    """Qué hay en cada archivo, sin su contenido: para la interfaz y para decir lo que se ha quedado fuera."""
    out: dict[tuple[str, str], dict] = {}
    for s in slices:
        d = out.setdefault((s.file, s.sheet or s.ref), {"file": s.file, "ref": f"{s.file}!{s.sheet}" if s.sheet else s.ref, "part": s.part, "n": s.n, "chars": 0, "cells": 0})
        d["chars"] += len(s.text)
        d["cells"] += len(s.cells)
    return list(out.values())


def render(chosen: list[Slice], every: list[Slice] | None = None) -> str:
    """El texto para el modelo: cada trozo con su dirección entre corchetes, y al final lo que no ha entrado."""
    out = [f"[{s.ref}]\n{s.text}" for s in chosen]
    fuera = [s.ref for s in every or [] if s.ref not in {c.ref for c in chosen}]
    if fuera:
        out.append("(No incluido por espacio: " + ", ".join(fuera[:25]) + (f" y {len(fuera) - 25} más" if len(fuera) > 25 else "") + ")")
    return "\n\n".join(out)
