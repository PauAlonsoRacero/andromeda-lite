"""
Generador de documentos binarios reales (Word, Excel, PDF) a partir de texto.

Cuando la IA pide crear un archivo .docx/.xlsx/.pdf, no basta con escribir el
texto y ponerle esa extensión: un .txt renombrado a .docx no abre en Word. Aquí
convertimos el contenido de texto en el formato binario correcto.

Las dependencias (python-docx, openpyxl, reportlab) ya están en requirements.txt
y empaquetadas en el .exe/.app (hiddenimports del spec). Si por lo que sea no
están disponibles en tiempo de ejecución, caemos a texto plano y avisamos.
"""

from __future__ import annotations

import csv
import re
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

# Extensiones que requieren generación binaria.
BINARY_EXTS = {".docx", ".xlsx", ".pdf", ".pptx"}


def is_binary_doc(path: str) -> bool:
    return Path(path).suffix.lower() in BINARY_EXTS


def build_document(abs_path: Path, text: str) -> None:
    """Escribe `text` como documento binario según la extensión de `abs_path`.

    Lanza ImportError si falta la librería, para que el llamador caiga a texto.
    """
    from app.docspec.schema import xml_safe
    text = xml_safe(text or "")                 # AUD-FILES-04: un \x07 o \x1b hacía fallar docx/xlsx/pptx
    ext = abs_path.suffix.lower()
    abs_path.parent.mkdir(parents=True, exist_ok=True)

    if ext in (".docx", ".pdf"):
        # P26: Markdown → especificación validada → render determinista (listas anidadas, tablas con comas entre
        # comillas, fórmulas solo declaradas, PDF con ajuste de línea). Si algo falla, el render anterior.
        try:
            from app.docspec.pipeline.pipeline import from_markdown
            from_markdown(abs_path, text)
            return
        except ImportError:
            raise
        except Exception:                                    # noqa: BLE001 — nunca peor que antes
            import logging
            logging.getLogger("andromeda.docgen").debug("docgen falló; render clásico", exc_info=True)
        {".docx": _build_docx, ".pdf": _build_pdf}[ext](abs_path, text)
    elif ext == ".xlsx":                                    # el clásico ya resolvía F4 (comillas, ceros, fórmulas)
        _build_xlsx(abs_path, text)
    elif ext == ".pptx":
        _build_pptx(abs_path, text)
    else:
        raise ValueError(f"Extensión no soportada para binario: {ext}")


def _build_docx(abs_path: Path, text: str) -> None:
    from docx import Document  # python-docx

    doc = Document()
    lines = text.splitlines() or [text]
    for line in lines:
        stripped = line.strip()
        # Encabezados markdown sencillos → estilos de Word
        if stripped.startswith("# "):
            doc.add_heading(stripped[2:].strip(), level=1)
        elif stripped.startswith("## "):
            doc.add_heading(stripped[3:].strip(), level=2)
        elif stripped.startswith("### "):
            doc.add_heading(stripped[4:].strip(), level=3)
        else:
            doc.add_paragraph(line)
    doc.save(str(abs_path))


_INT_RE = re.compile(r"^-?(0|[1-9]\d*)$")
_FLOAT_RE = re.compile(r"^-?(0|[1-9]\d*)\.\d+$")
_MD_SEP_RE = re.compile(r"^\|?[\s:|-]*-[\s:|-]*\|?$")


def _convert_cell(value: str):
    """Número si es un número «limpio»; texto en cualquier otro caso.

    «007» (código), «+34600…» (teléfono) o «1e5x» se quedan como texto: convertirlos
    destruiría el dato.
    """
    v = value.strip()
    if _INT_RE.match(v):
        return int(v)
    if _FLOAT_RE.match(v):
        return float(v)
    return value


def _table_rows(text: str):
    """Filas si el texto ES una tabla; None si no lo es (entonces, una celda por línea).

    Tabla = tabulador (decisión explícita), tabla markdown, o CSV de ≥2 filas con
    el mismo número (≥2) de columnas. Una frase con comas no es una tabla.
    """
    lineas = [l for l in text.splitlines() if l.strip()]
    if not lineas:
        return None
    # tabla markdown
    if all(l.strip().startswith("|") and l.strip().endswith("|") for l in lineas):
        filas = []
        for l in lineas:
            if _MD_SEP_RE.match(l.strip()):
                continue
            filas.append([c.strip() for c in l.strip().strip("|").split("|")])
        return filas or None
    delim = "\t" if any("\t" in l for l in lineas) else ","
    filas = list(csv.reader(lineas, delimiter=delim, skipinitialspace=(delim == ",")))
    anchos = {len(f) for f in filas}
    if len(anchos) == 1 and next(iter(anchos)) >= 2 and (delim == "\t" or len(filas) >= 2):
        return filas
    return None


def _md_row(line: str) -> bool:
    t = line.strip()
    return len(t) > 1 and t.startswith("|") and t.endswith("|")


def _embedded_md_table(text: str):
    """AUD-FILES-10: «# Título» + texto + una tabla Markdown → (líneas antes, filas de la tabla, líneas después). Antes, en cuanto
    había una línea que no era de la tabla, CADA línea (también «| 1,5 | 2 |») iba entera a una celda de la columna A."""
    lineas = text.splitlines()
    ini = fin = 0
    i = 0
    while i < len(lineas):
        if _md_row(lineas[i]):
            j = i
            while j < len(lineas) and _md_row(lineas[j]):
                j += 1
            if j - i > fin - ini:
                ini, fin = i, j
            i = j
        else:
            i += 1
    filas = _table_rows("\n".join(lineas[ini:fin])) if fin - ini >= 2 else None
    if not filas or len(filas) < 2:
        return None
    limpio = lambda ls: [re.sub(r"^#{1,6}\s+", "", x).strip() for x in ls if x.strip()]   # noqa: E731
    return limpio(lineas[:ini]), filas, limpio(lineas[fin:])


def _build_xlsx(abs_path: Path, text: str) -> None:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    filas = _table_rows(text)
    antes: list[str] = []
    despues: list[str] = []
    if filas is None:
        incrustada = _embedded_md_table(text)
        if incrustada:
            antes, filas, despues = incrustada
            convertir = True
        else:
            filas = [[l] for l in text.splitlines()]
            convertir = False
    else:
        convertir = True
    for linea in antes:
        ws.append([linea])
    for fila in filas:
        celdas = [_convert_cell(c) if convertir else c for c in fila]
        ws.append(celdas)
    for linea in despues:
        ws.append([linea])
    # Un texto que empieza por «=» no debe guardarse como fórmula.
    for fila in ws.iter_rows():
        for celda in fila:
            if celda.data_type == "f":
                celda.data_type = "s"
    wb.save(str(abs_path))


_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
_BULLET_RE = re.compile(r"^\s*[-*•]\s+(.*)$")


def _covered_fonts(text: str, regular: str, bold: str) -> tuple[str, str]:
    """Usa una pareja con cobertura completa si Vera perdería caracteres como ₂."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    required = {ord(c) for c in text if not c.isspace()}

    def covers(pair):
        return all(required.issubset(pdfmetrics.getFont(name).face.charToGlyph) for name in pair)

    default = regular, bold
    if covers(default):
        return default
    fallback = "WorkSans-Regular", "WorkSans-Bold"
    for name in fallback:
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, str(Path(__file__).resolve().parents[1] / "artifacts" / "fonts" / (name + ".ttf"))))
    if not covers(fallback):
        return default
    pdfmetrics.registerFontFamily(fallback[0], normal=fallback[0], bold=fallback[1],
                                  italic=fallback[0], boldItalic=fallback[1])
    return fallback


def _pdf_font_names(text: str) -> tuple[str, str]:
    """(normal, negrita). Vera va incluida con reportlab (Latin ampliado, €, «»);
    para chino/japonés/coreano se usa la fuente CID de Adobe que reportlab trae."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.lib.fonts import addMapping

    if _CJK_RE.search(text):
        from reportlab.pdfbase.cidfonts import UnicodeCIDFont
        if "STSong-Light" not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
            for b, i in ((0, 0), (1, 0), (0, 1), (1, 1)):
                addMapping("STSong-Light", b, i, "STSong-Light")
        return "STSong-Light", "STSong-Light"

    import reportlab
    from reportlab.pdfbase.ttfonts import TTFont
    if "Vera" not in pdfmetrics.getRegisteredFontNames():
        carpeta = Path(reportlab.__file__).parent / "fonts"
        for name, file in (("Vera", "Vera.ttf"), ("Vera-Bold", "VeraBd.ttf"),
                           ("Vera-Italic", "VeraIt.ttf"), ("Vera-BoldItalic", "VeraBI.ttf")):
            font = TTFont(name, str(carpeta / file))
            # Vera carece de guion inseparable. Reutiliza el glifo y el ancho del guion
            # conservando U+2011 en el mapa Unicode y en la verificación del PDF.
            if not font.face.charToGlyph.get(0x2011):
                font.face.charToGlyph[0x2011] = font.face.charToGlyph[45]
                font.face.charWidths[0x2011] = font.face.charWidths[45]
            pdfmetrics.registerFont(font)
        for b, i, n in ((0, 0, "Vera"), (1, 0, "Vera-Bold"), (0, 1, "Vera-Italic"), (1, 1, "Vera-BoldItalic")):
            addMapping("Vera", b, i, n)
    return ("Vera", "Vera-Bold") if text.isascii() else _covered_fonts(text, "Vera", "Vera-Bold")


def _inline(line: str) -> str:
    """Escapa el marcado de reportlab y convierte **negrita** de markdown."""
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", xml_escape(line))


def _build_pdf(abs_path: Path, text: str) -> None:
    """PDF con párrafos que ajustan línea, paginan y llevan encabezados/listas markdown."""
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import cm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    normal, negrita = _pdf_font_names(text)
    cuerpo = ParagraphStyle("cuerpo", fontName=normal, fontSize=11, leading=15, alignment=TA_LEFT)
    estilos_h = {
        1: ParagraphStyle("h1", parent=cuerpo, fontName=negrita, fontSize=20, leading=25, spaceBefore=10, spaceAfter=8),
        2: ParagraphStyle("h2", parent=cuerpo, fontName=negrita, fontSize=16, leading=20, spaceBefore=8, spaceAfter=6),
        3: ParagraphStyle("h3", parent=cuerpo, fontName=negrita, fontSize=13, leading=17, spaceBefore=6, spaceAfter=4),
    }
    lista = ParagraphStyle("lista", parent=cuerpo, leftIndent=18, bulletIndent=6)

    historia = []
    for linea in text.splitlines():
        s = linea.rstrip()
        if not s.strip():
            historia.append(Spacer(1, 7))
            continue
        m = re.match(r"^\s*(#{1,3})\s+(.*)$", s)
        if m:
            historia.append(Paragraph(_inline(m.group(2).strip()), estilos_h[len(m.group(1))]))
            continue
        b = _BULLET_RE.match(s)
        if b:
            historia.append(Paragraph(_inline(b.group(1)), lista, bulletText="•"))
            continue
        historia.append(Paragraph(_inline(s), cuerpo))
    if not historia:
        historia.append(Spacer(1, 1))

    doc = SimpleDocTemplate(str(abs_path), pagesize=A4, leftMargin=2 * cm, rightMargin=2 * cm,
                            topMargin=2 * cm, bottomMargin=2 * cm)
    doc.build(historia)


# ── .pptx (1.4) ─────────────────────────────────────────────────────────────
# Formato de entrada (markdown sencillo):
#   # Título de la presentación        → diapositiva de portada (la línea siguiente no vacía es el subtítulo)
#   ## Título de diapositiva           → diapositiva nueva
#   - punto  /  "  - subpunto"         → viñetas (dos espacios = un nivel más)
#   | a | b |  (tabla markdown)        → tabla en la diapositiva
#   Notas: texto…                      → notas del orador (hasta la siguiente diapositiva)
PPTX_MAX_SLIDES, PPTX_MAX_BULLETS, PPTX_MAX_TEXT = 60, 12, 300
_NOTES_RE = re.compile(r"^\s*(notas?|notes?)\s*:\s*(.*)$", re.IGNORECASE)


def parse_slides(text: str) -> list[dict]:
    """Texto → [{title, subtitle, bullets:[(nivel, texto)], table:[[celdas]], notes}]; la primera es la portada si empieza con «# »."""
    slides: list[dict] = []
    cur: dict | None = None
    en_notas = False
    for raw in text.splitlines():
        line = raw.rstrip()
        s = line.strip()
        if s.startswith("# ") or s.startswith("## "):
            cur = {"title": s.lstrip("#").strip(), "subtitle": "", "bullets": [], "table": [], "notes": "", "cover": s.startswith("# ")}
            slides.append(cur)
            en_notas = False
            continue
        if cur is None:
            if not s:
                continue
            cur = {"title": "", "subtitle": "", "bullets": [], "table": [], "notes": "", "cover": False}
            slides.append(cur)
        m = _NOTES_RE.match(line)
        if m:
            en_notas = True
            cur["notes"] = m.group(2).strip()
            continue
        if en_notas:
            cur["notes"] = (cur["notes"] + "\n" + s).strip() if s else cur["notes"]
            continue
        if not s:
            continue
        if s.startswith("|"):
            if not _MD_SEP_RE.match(s):
                cur["table"].append([c.strip() for c in s.strip("|").split("|")])
            continue
        b = re.match(r"^(\s*)[-*•]\s+(.*)$", line)
        if b:
            cur["bullets"].append((min(len(b.group(1)) // 2, 2), b.group(2).strip()))
        elif cur["cover"] and not cur["subtitle"]:
            cur["subtitle"] = s
        else:
            cur["bullets"].append((0, s))
    return slides[:PPTX_MAX_SLIDES]


def _build_pptx(abs_path: Path, text: str) -> None:
    build_pptx_slides(abs_path, parse_slides(text))


def build_pptx_slides(abs_path: Path, slides: list[dict]) -> None:
    """Renderiza diapositivas ya estructuradas (de `parse_slides` o del guion declarativo de docspec)."""
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import PP_ALIGN
    from pptx.util import Emu, Inches, Pt

    if not slides:
        raise ValueError("la presentación está vacía: escribe al menos «# Título»")
    BG, FG, SUB, ACC = RGBColor(0x14, 0x16, 0x1C), RGBColor(0xF2, 0xF4, 0xF8), RGBColor(0xA8, 0xB0, 0xC0), RGBColor(0x5B, 0x8D, 0xEF)
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    W, H = prs.slide_width, prs.slide_height

    def corta(t: str) -> str:
        t = " ".join(str(t).split())
        return t if len(t) <= PPTX_MAX_TEXT else t[:PPTX_MAX_TEXT - 1] + "…"

    def estilo(par, size, color, bold=False):
        par.alignment = PP_ALIGN.LEFT
        for r in par.runs:
            r.font.size, r.font.bold, r.font.color.rgb = Pt(size), bold, color

    for sd in slides:
        layout = prs.slide_layouts[0 if sd["cover"] else 5 if sd["table"] else 1]
        sl = prs.slides.add_slide(layout)
        fondo = sl.background.fill
        fondo.solid()
        fondo.fore_color.rgb = BG
        barra = sl.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, Emu(int(W * 0.012)), H)
        barra.fill.solid(); barra.fill.fore_color.rgb = ACC; barra.line.fill.background()
        t = sl.shapes.title
        t.text_frame.text = corta(sd["title"]) or " "
        estilo(t.text_frame.paragraphs[0], 44 if sd["cover"] else 32, FG, bold=True)
        if sd["cover"]:
            t.left, t.top, t.width, t.height = Inches(1), Inches(2.4), Inches(11.3), Inches(1.6)
            sub = sl.placeholders[1]
            sub.text_frame.text = corta(sd["subtitle"])
            sub.left, sub.top, sub.width, sub.height = Inches(1), Inches(4.1), Inches(11.3), Inches(1.2)
            if sd["subtitle"]:
                estilo(sub.text_frame.paragraphs[0], 22, SUB)
        else:
            t.left, t.top, t.width, t.height = Inches(0.7), Inches(0.4), Inches(11.9), Inches(1.0)
            if sd["table"]:
                filas = [r[:8] for r in sd["table"][:15]]
                ncol = max(len(r) for r in filas)
                tabla = sl.shapes.add_table(len(filas), ncol, Inches(0.7), Inches(1.7), Inches(11.9), Inches(0.65) * len(filas)).table
                for i, fila in enumerate(filas):
                    for j in range(ncol):
                        c = tabla.cell(i, j)
                        c.text = corta(fila[j]) if j < len(fila) else ""
                        estilo(c.text_frame.paragraphs[0], 22, FG, bold=(i == 0))
                        c.fill.solid(); c.fill.fore_color.rgb = RGBColor(0x2A, 0x33, 0x4A) if i == 0 else RGBColor(0x1E, 0x22, 0x2C)
            else:
                cuerpo = sl.placeholders[1]
                cuerpo.left, cuerpo.top, cuerpo.width, cuerpo.height = Inches(0.9), Inches(1.7), Inches(11.5), Inches(5.2)
                tf = cuerpo.text_frame
                puntos = sd["bullets"][:PPTX_MAX_BULLETS]
                tam = 26 if len(puntos) <= 5 else 22 if len(puntos) <= 8 else 18
                for i, (nivel, txt) in enumerate(puntos):
                    par = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
                    par.text, par.level = corta(txt), nivel
                    estilo(par, tam - 3 * nivel, FG if nivel == 0 else SUB)
                if not puntos:
                    tf.text = ""
        if sd["notes"]:
            sl.notes_slide.notes_text_frame.text = sd["notes"][:2000]
    prs.save(str(abs_path))
