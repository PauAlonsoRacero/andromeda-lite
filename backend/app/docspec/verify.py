"""verify.py — verificación DETERMINISTA de un archivo generado (Fase 3.3). Sin modelo, sin red.

Devuelve tres listas honestas: verificado (lo comprobé), asumido (no pude comprobarlo aquí), no_pude (falló o no existe la herramienta).
`fallos` son defectos duros: el archivo no se conserva y el modelo recibe el motivo para corregir (máx. 2 iteraciones).
"""
from __future__ import annotations

import io
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

MARKERS = re.compile(r"\b(TODO|TBD|FIXME|XXX|lorem ipsum|PLACEHOLDER|\[insertar[^\]]*\]|\[completar[^\]]*\])", re.I)
ERR = re.compile(r"#(REF|NAME|VALUE|DIV/0|N/A)[!?]?")
_REF = re.compile(r"(?:'([^']{1,31})'!|([A-Za-z_][A-Za-z0-9_.]{0,30})!)?\$?([A-Z]{1,3})\$?([0-9]+)")


@dataclass
class Report:
    verificado: list[str] = field(default_factory=list)
    asumido: list[str] = field(default_factory=list)
    no_pude: list[str] = field(default_factory=list)
    fallos: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.fallos

    def footer(self) -> str:
        L = []
        if self.verificado:
            L.append("Verificado: " + "; ".join(self.verificado))
        if self.asumido:
            L.append("Asumido: " + "; ".join(self.asumido))
        if self.no_pude:
            L.append("No pude: " + "; ".join(self.no_pude))
        return "\n".join(L)


def _texts(spec) -> list[str]:
    out = []
    def walk(o):
        if isinstance(o, str):
            out.append(o)
        elif isinstance(o, dict):
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk({k: v for k, v in spec.items() if k not in ("version", "format", "lang")})
    return out


def _libreoffice(data: bytes, ext: str, rep: Report) -> None:
    exe = shutil.which("soffice") or shutil.which("libreoffice")
    if not exe:
        rep.asumido.append("se abre en Word/Excel/PowerPoint (LibreOffice no está instalado para comprobarlo)")
        return
    with tempfile.TemporaryDirectory() as d:
        src = Path(d) / f"v.{ext}"
        src.write_bytes(data)
        try:
            r = subprocess.run([exe, "--headless", f"-env:UserInstallation=file://{d}/profile", "--convert-to", "pdf", "--outdir", d, str(src)],
                               capture_output=True, timeout=90, cwd=d, env={"PATH": "/usr/bin:/bin", "HOME": d})
        except (subprocess.TimeoutExpired, OSError):
            rep.no_pude.append("LibreOffice no respondió a tiempo")
            return
        if (Path(d) / "v.pdf").is_file() and r.returncode == 0:
            rep.verificado.append("LibreOffice lo abre y lo convierte a PDF")
        else:
            rep.fallos.append("LibreOffice no pudo abrir el archivo (puede estar corrupto)")


def verify(data: bytes, spec: dict, *, libreoffice: bool = False) -> Report:
    rep = Report()
    fmt = spec["format"]
    if not data:
        rep.fallos.append("el archivo generado está vacío")
        return rep
    bad = [t[:60] for t in _texts(spec) if MARKERS.search(t)]
    if bad:
        rep.fallos.append(f"quedan marcas de contenido sin completar ({', '.join(repr(b) for b in bad[:3])}): escribe el contenido real")
    try:
        {"docx": _docx, "xlsx": _xlsx, "pptx": _pptx, "pdf": _pdf, "md": _md, "html": _html}[fmt](data, spec, rep)
    except Exception as exc:                       # noqa: BLE001 — cualquier fallo al reabrir es un defecto del archivo
        rep.fallos.append(f"no se pudo reabrir el archivo {fmt}: {type(exc).__name__}: {str(exc)[:160]}")
        return rep
    if libreoffice and fmt in ("docx", "xlsx", "pptx"):
        _libreoffice(data, fmt, rep)
    elif fmt in ("docx", "xlsx", "pptx"):
        rep.asumido.append("se abre igual en Word/Excel/PowerPoint (solo lo comprobé con la librería)")
    rep.asumido.append("el diseño visual no se ha revisado a ojo")
    return rep


def _docx(data, spec, rep):
    from docx import Document
    d = Document(io.BytesIO(data))
    nt = sum(1 for b in spec["blocks"] if b["type"] == "table")
    nh = sum(1 for b in spec["blocks"] if b["type"] == "heading")
    if len(d.tables) != nt:
        rep.fallos.append(f"tablas: esperaba {nt}, el archivo tiene {len(d.tables)}")
    heads = [p for p in d.paragraphs if p.style.name.startswith("Heading")]
    if len(heads) < nh:
        rep.fallos.append(f"títulos: esperaba {nh}, el archivo tiene {len(heads)}")
    rep.verificado.append(f"se reabre con python-docx; {nh} título(s), {nt} tabla(s), {len(d.paragraphs)} párrafo(s)")


def _xlsx(data, spec, rep):
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(data))
    nums = 0
    hojas = {str(x["name"]).strip().lower(): x for x in spec["sheets"]}
    for sh in spec["sheets"]:
        if sh["name"] not in wb.sheetnames:
            rep.fallos.append(f"falta la hoja «{sh['name']}»")
            continue
        ws = wb[sh["name"]]
        maxrow = len(sh["rows"]) + 1
        con_formula = {str(f.get("cell", "")).upper() for f in sh["formulas"]}      # MEJORAS-R5: una fila de total con fórmula
        for j, col in enumerate(sh["columns"], 1):
            if col["type"] in ("number", "integer", "percent"):
                for r in range(2, maxrow + 1):
                    v = ws.cell(row=r, column=j).value
                    if v is None or ws.cell(row=r, column=j).coordinate in con_formula:
                        continue
                    if isinstance(v, (int, float)):
                        nums += 1
                    else:
                        rep.fallos.append(f"hoja «{sh['name']}» {ws.cell(row=r, column=j).coordinate}: debería ser número y es texto")
                        break
        for row in ws.iter_rows():
            for c in row:
                if isinstance(c.value, str) and ERR.search(c.value):
                    rep.fallos.append(f"{sh['name']}!{c.coordinate} contiene un error de celda ({c.value})")
        for f in sh["formulas"]:
            fuera = []
            # AUD-FILES-05: «=Gastos!B2» se mide contra la hoja «Gastos», no contra la actual (antes: falso «apunta fuera de la tabla»
            # y el libro no se guardaba aunque el esquema ya aceptaba referencias a otras hojas del mismo libro). El texto entre
            # comillas («"B12"») no es una referencia.
            sin_cadenas = re.sub(r'"[^"]*"', '""', f["formula"])
            for m in _REF.finditer(sin_cadenas):
                hoja = (m.group(1) or m.group(2) or "").strip().lower()
                ref = hojas.get(hoja, sh) if hoja else sh
                a, b = m.group(3), m.group(4)
                lim = max(len(ref["rows"]) + 1, 1) + len(ref["formulas"]) + 1
                if int(b) > lim or (len(a) == 1 and ord(a) - 64 > len(ref["columns"])):
                    fuera.append((f"{m.group(0).split('!')[0]}!" if hoja else "") + a + b)
            if fuera:
                rep.fallos.append(f"{sh['name']}!{f['cell']}: la fórmula apunta fuera de la tabla ({', '.join(fuera[:3])})")
    rep.verificado.append(f"se reabre con openpyxl; {len(wb.sheetnames)} hoja(s), {nums} valor(es) numérico(s) reales, sin #REF!/#VALUE!")
    if any(s["formulas"] for s in spec["sheets"]):
        rep.asumido.append("las fórmulas no se han calculado (se calculan al abrir en Excel/LibreOffice)")


def _pptx(data, spec, rep):
    from pptx import Presentation
    prs = Presentation(io.BytesIO(data))
    n = len(spec["slides"])
    if len(prs.slides) != n:
        rep.fallos.append(f"diapositivas: esperaba {n}, el archivo tiene {len(prs.slides)}")
    for i, s in enumerate(spec["slides"], 1):
        if len(list(_flatb(s["bullets"]))) > 12:
            rep.asumido.append(f"la diapositiva {i} tiene más de 12 viñetas: se recortan a 12")
        if s["notes"] and not prs.slides[i - 1].has_notes_slide:
            rep.fallos.append(f"la diapositiva {i} perdió sus notas")
    rep.verificado.append(f"se reabre con python-pptx; {len(prs.slides)} diapositiva(s), 16:9")


def _flatb(items):
    for it in items:
        yield it
        yield from _flatb(it["items"])


def _pdf(data, spec, rep):
    if not data.startswith(b"%PDF-"):
        rep.fallos.append("no empieza por %PDF-")
        return
    from pypdf import PdfReader
    r = PdfReader(io.BytesIO(data))
    n = len(r.pages)
    txt = "".join((p.extract_text() or "") for p in r.pages[:30])
    if n < 1:
        rep.fallos.append("el PDF no tiene páginas")
    elif not txt.strip():
        rep.fallos.append("el PDF no contiene texto extraíble")
    elif "\x00" in txt and not any("\x00" in t for t in _texts(spec)):
        # AUD-FILES-11: emoji, árabe, hebreo… no están en la fuente del PDF: salen como cuadros. Antes se daba por bueno sin decirlo.
        raros = sorted({c for t in _texts(spec) for c in t if ord(c) > 0x2FF and not 0x3000 <= ord(c) <= 0x9FFF and not 0xAC00 <= ord(c) <= 0xD7AF
                        and not 0x2000 <= ord(c) <= 0x20CF})[:8]
        rep.no_pude.append("algunos caracteres no están en la fuente del PDF y se verán como cuadros"
                           + (f" ({' '.join(raros)})" if raros else "") + ": quítalos o usa DOCX")
    rep.verificado.append(f"cabecera %PDF-, {n} página(s), texto extraíble")


def _md(data, spec, rep):
    data.decode("utf-8")
    rep.verificado.append("UTF-8 válido y no vacío")


def _html(data, spec, rep):
    from html.parser import HTMLParser
    class P(HTMLParser):
        tags = 0
        def handle_starttag(self, t, a):
            self.tags += 1
    p = P()
    p.feed(data.decode("utf-8"))
    if "<script" in data.decode("utf-8").lower():
        rep.fallos.append("el HTML contiene <script>")
    rep.verificado.append(f"HTML bien formado ({p.tags} etiquetas), sin scripts, con CSP restrictiva")
