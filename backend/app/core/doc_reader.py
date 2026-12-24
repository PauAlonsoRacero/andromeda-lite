"""doc_reader.py — DocumentReader: PDF, Word, Excel, CSV y texto (§4.23-1, §4.24-2, Anexo A).

Contrato: read_document(path, tables=False) -> {kind, name, pages[{n, text, name?}], tables[], warnings[],
chars, total_pages?}. Errores con DocError y mensaje en español. El texto extraído es DATO NO CONFIABLE:
se entrega envuelto (wrap_external) y nunca se obtiene de él una orden de herramienta.

La lectura corre en un SUBPROCESO con tiempo y memoria limitados (`read_document_isolated`). Dentro de
PyInstaller `sys.executable` es la propia app, por eso se relanza con `--doc-worker` (ver `worker_main`).
Límites de memoria: RLIMIT_AS en Linux/macOS (en macOS su efecto NO está comprobado) y Job Object en Windows
(NO probado aquí: implementado a ciegas, verificar en una máquina Windows real).
"""
from __future__ import annotations

import csv
import io
import json
import logging
import os
import subprocess
import sys
import zipfile
from pathlib import Path

MAX_BYTES = 25 * 1024 * 1024
MAX_PAGES = 200
MAX_CHARS = 400_000
MAX_ZIP_UNCOMPRESSED = 200 * 1024 * 1024
MAX_ZIP_RATIO = 100
MAX_ZIP_ENTRIES = 5000
MAX_ROWS, MAX_COLS = 2000, 60
WORKER_MEMORY = 2 * 2**30
WORKER_FLAG = "--doc-worker"
SUPPORTED = (".pdf", ".docx", ".xlsx", ".pptx", ".csv", ".txt", ".md")


class DocError(Exception):
    pass


def _check_zip(path: Path) -> None:
    try:
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()
            total = sum(i.file_size for i in infos)
            comp = max(1, sum(i.compress_size for i in infos))
            if len(infos) > MAX_ZIP_ENTRIES or total > MAX_ZIP_UNCOMPRESSED or total / comp > MAX_ZIP_RATIO:
                raise DocError("archivo comprimido sospechoso (posible zip-bomb)")
    except zipfile.BadZipFile as e:
        raise DocError("el archivo está corrupto o no es un documento de Office") from e


def _pdf(path: Path, tables: bool) -> dict:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError
    try:
        r = PdfReader(str(path))
        if r.is_encrypted:
            try:
                if not r.decrypt(""):
                    raise DocError("PDF protegido con contraseña")
            except DocError:
                raise
            except Exception as e:                                       # noqa: BLE001
                raise DocError("PDF cifrado que no se puede abrir") from e
        n = len(r.pages)
        pages, warns, empty = [], [], 0
        for i, pg in enumerate(r.pages[:MAX_PAGES]):
            t = (pg.extract_text() or "").strip()
            if not t:
                empty += 1
            pages.append({"n": i + 1, "text": t})
    except PdfReadError as e:
        raise DocError("el PDF está corrupto o no se puede leer") from e
    if n > MAX_PAGES:
        warns.append(f"solo se leyeron {MAX_PAGES} de {n} páginas")
    if pages and empty / len(pages) > 0.5:
        warns.append("más de la mitad de las páginas no tienen texto: parece un PDF escaneado "
                     "(hace falta OCR o un modelo de visión)")
    tabs = []
    if tables:
        try:
            import pdfplumber
        except ImportError:
            warns.append("pdfplumber no está instalado: no se extrajeron tablas")
        else:
            with pdfplumber.open(str(path)) as pdf:
                for i, pg in enumerate(pdf.pages[:MAX_PAGES]):
                    for t in pg.extract_tables():
                        tabs.append({"page": i + 1, "rows": [[(c or "").strip() for c in row] for row in t]})
    return {"kind": "pdf", "pages": pages, "tables": tabs, "warnings": warns, "total_pages": n}


def _docx(path: Path) -> dict:
    _check_zip(path)
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    try:
        doc = Document(str(path))
    except Exception as e:                                               # noqa: BLE001
        raise DocError("el documento Word está corrupto o no se puede leer") from e
    out, tabs = [], []
    for el in doc.element.body.iterchildren():
        tag = el.tag.rsplit("}", 1)[-1]
        if tag == "p":
            p = Paragraph(el, doc)
            txt = p.text.strip()
            if not txt:
                continue
            st = (p.style.name or "").lower() if p.style is not None else ""
            if st.startswith(("heading 1", "título 1", "title")):
                txt = "# " + txt
            elif st.startswith(("heading 2", "título 2")):
                txt = "## " + txt
            elif st.startswith(("heading", "título")):
                txt = "### " + txt
            elif "list" in st or "lista" in st:
                txt = "- " + txt
            out.append(txt)
        elif tag == "tbl":
            t = Table(el, doc)
            rows = [[c.text.strip() for c in r.cells] for r in t.rows]
            tabs.append({"rows": rows})
            out.append("\n".join("| " + " | ".join(r) + " |" for r in rows))
    return {"kind": "docx", "pages": [{"n": 1, "text": "\n\n".join(out)}], "tables": tabs, "warnings": []}


def _xlsx(path: Path) -> dict:
    _check_zip(path)
    from openpyxl import load_workbook
    try:
        wb = load_workbook(str(path), read_only=True, data_only=True)
    except Exception as e:                                               # noqa: BLE001
        raise DocError("el libro de Excel está corrupto o no se puede leer") from e
    sheets, warns = [], []
    for ws in wb.worksheets:
        rows = []
        for i, row in enumerate(ws.iter_rows(values_only=True)):
            if i >= MAX_ROWS:
                warns.append(f"hoja «{ws.title}» recortada a {MAX_ROWS} filas")
                break
            rows.append(["" if v is None else str(v) for v in row[:MAX_COLS]])
        sheets.append({"n": len(sheets) + 1, "name": ws.title, "text": "\n".join(" | ".join(r) for r in rows)})
    warns += _formulas_sin_valor(path)
    return {"kind": "xlsx", "pages": sheets, "tables": [], "warnings": warns}


def _pptx(path: Path) -> dict:
    """Una «página» por diapositiva: título, viñetas con sangría, tablas y notas del orador (todo es DATO, nada se ejecuta)."""
    _check_zip(path)
    from pptx import Presentation
    try:
        prs = Presentation(str(path))
    except Exception as e:                                               # noqa: BLE001
        raise DocError("la presentación está corrupta o no se puede leer") from e
    pages, tabs, warns = [], [], []
    for i, sl in enumerate(prs.slides):
        if i >= MAX_PAGES:
            warns.append(f"solo se leyeron {MAX_PAGES} de {len(prs.slides)} diapositivas")
            break
        L = []
        title = sl.shapes.title.text_frame.text.strip() if sl.shapes.title is not None and sl.shapes.title.has_text_frame else ""
        if title:
            L.append("# " + title)
        for sh in sl.shapes:
            if sh.has_text_frame and sh != sl.shapes.title:
                for par in sh.text_frame.paragraphs:
                    t = "".join(r.text for r in par.runs).strip()
                    if t:
                        L.append("  " * par.level + "- " + t)
            elif getattr(sh, "has_table", False) and sh.has_table:
                rows = [[c.text.strip() for c in r.cells] for r in sh.table.rows]
                tabs.append({"page": i + 1, "rows": rows})
                L.append("\n".join("| " + " | ".join(r) + " |" for r in rows))
        if sl.has_notes_slide:
            nt = sl.notes_slide.notes_text_frame.text.strip()
            if nt:
                L.append("Notas: " + nt)
        pages.append({"n": i + 1, "text": "\n".join(L)})
    if pages and all(not p["text"] for p in pages):
        warns.append("las diapositivas no tienen texto (¿solo imágenes?)")
    return {"kind": "pptx", "pages": pages, "tables": tabs, "warnings": warns, "total_pages": len(prs.slides)}


def _formulas_sin_valor(path: Path) -> list[str]:
    """Una celda con fórmula cuyo valor en caché está vacío (libro generado por código y nunca abierto en Excel)."""
    from openpyxl import load_workbook
    avisos = []
    try:
        wf = load_workbook(str(path), read_only=True, data_only=False)
        wv = load_workbook(str(path), read_only=True, data_only=True)
        for sf, sv in zip(wf.worksheets, wv.worksheets, strict=True):
            n = 0
            for rf, rv in zip(sf.iter_rows(max_row=MAX_ROWS, values_only=True),
                              sv.iter_rows(max_row=MAX_ROWS, values_only=True), strict=False):
                n += sum(1 for f, v in zip(rf, rv, strict=False) if isinstance(f, str) and f.startswith("=") and v is None)
            if n:
                avisos.append(f"hoja «{sf.title}»: {n} celda(s) con fórmula sin valor calculado (ábrelo y guárdalo en Excel)")
    except Exception:                                                    # noqa: BLE001 — es solo un aviso
        pass
    return avisos


def _texto(path: Path) -> str:
    """30-nov: UTF-8 o, si no lo es, Windows-1252/Latin-1 (antes salían «�» en un CSV exportado de Excel en Windows)."""
    from app.platform_support.text_encoding import decode_lossy
    return decode_lossy(path.read_bytes())


def _csv(path: Path) -> dict:
    txt = _texto(path)
    try:
        dialect = csv.Sniffer().sniff(txt[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = []
    for i, r in enumerate(csv.reader(io.StringIO(txt), dialect)):
        if i >= MAX_ROWS:
            break
        rows.append(" | ".join(r[:MAX_COLS]))
    return {"kind": "csv", "pages": [{"n": 1, "text": "\n".join(rows)}], "tables": [], "warnings": []}


def read_document(path: str | Path, tables: bool = False) -> dict:
    p = Path(path)
    if not p.is_file():
        raise DocError("el archivo no existe")
    if p.stat().st_size > MAX_BYTES:
        raise DocError(f"archivo demasiado grande (máx. {MAX_BYTES // 2**20} MB)")
    ext = p.suffix.lower()
    if ext == ".pdf":
        if p.read_bytes()[:5] != b"%PDF-":
            raise DocError("la extensión dice PDF pero el contenido no lo es")
        res = _pdf(p, tables)
    elif ext == ".docx":
        res = _docx(p)
    elif ext == ".xlsx":
        res = _xlsx(p)
    elif ext == ".pptx":
        res = _pptx(p)
    elif ext == ".csv":
        res = _csv(p)
    elif ext in (".txt", ".md"):
        res = {"kind": "text", "pages": [{"n": 1, "text": _texto(p)}],
               "tables": [], "warnings": []}
    else:
        raise DocError(f"formato {ext or 'sin extensión'} no soportado")
    total, cut = 0, False
    for pg in res["pages"]:
        room = MAX_CHARS - total
        if len(pg["text"]) > room:
            pg["text"] = pg["text"][:max(room, 0)]
            cut = True
        total += len(pg["text"])
    if cut:
        res["warnings"].append("texto recortado por tamaño")
    res["name"] = p.name
    res["chars"] = total
    return res


def describe(res: dict) -> str:
    """Qué se leyó y qué se omitió («12 de 40 páginas, 2 tablas»)."""
    leidas = len(res.get("pages", []))
    total = res.get("total_pages", leidas)
    partes = [f"{leidas} de {total} {'diapositivas' if res.get('kind') == 'pptx' else 'páginas'}" if res.get("kind") in ("pdf", "pptx") else
              f"{leidas} hoja(s)" if res.get("kind") == "xlsx" else f"{res.get('chars', 0)} caracteres"]
    if res.get("tables"):
        partes.append(f"{len(res['tables'])} tabla(s)")
    if res.get("warnings"):
        partes.append("avisos: " + "; ".join(res["warnings"]))
    return f"{res.get('name', 'documento')}: " + ", ".join(partes)


# ── subproceso aislado ──────────────────────────────────────────────────────
def _limit_memory() -> None:
    """Límite de memoria del proceso trabajador. Best effort: se documenta lo que NO está probado."""
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            class _Basic(ctypes.Structure):
                _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                            ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                            ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                            ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                            ("SchedulingClass", wintypes.DWORD)]

            class _IO(ctypes.Structure):
                _fields_ = [(n, ctypes.c_uint64) for n in ("a", "b", "c", "d", "e", "f")]

            class _Ext(ctypes.Structure):
                _fields_ = [("BasicLimitInformation", _Basic), ("IoInfo", _IO), ("ProcessMemoryLimit", ctypes.c_size_t),
                            ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                            ("PeakJobMemoryUsed", ctypes.c_size_t)]
            k = ctypes.windll.kernel32
            job = k.CreateJobObjectW(None, None)
            info = _Ext()
            info.BasicLimitInformation.LimitFlags = 0x100          # JOB_OBJECT_LIMIT_PROCESS_MEMORY
            info.ProcessMemoryLimit = WORKER_MEMORY
            k.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
            k.AssignProcessToJobObject(job, k.GetCurrentProcess())
        else:
            import resource
            resource.setrlimit(resource.RLIMIT_AS, (WORKER_MEMORY, WORKER_MEMORY))
    except Exception:                                                    # noqa: BLE001
        pass


def worker_main(argv: list[str]) -> int:
    """Punto de entrada del trabajador: `--doc-worker <ruta> <0|1>` → JSON por stdout."""
    _limit_memory()
    path, tables = argv[0], argv[1] == "1"
    try:
        print(json.dumps({"ok": read_document(path, tables)}))
    except DocError as e:
        print(json.dumps({"error": str(e)}))
    except MemoryError:
        print(json.dumps({"error": "el documento necesita demasiada memoria"}))
    return 0


def _worker_command(path: str, tables: bool) -> list[str]:
    flag = "1" if tables else "0"
    if getattr(sys, "frozen", False):            # PyInstaller: relanzar la propia app con un argumento oculto
        return [sys.executable, WORKER_FLAG, path, flag]
    here = str(Path(__file__).resolve().parents[2])        # carpeta «backend»
    # `-I` ignora el «site» del usuario (pip install --user) y el entorno filtrado quita APPDATA: en Windows con Python
    # instalado para todos los usuarios eso dejaba al trabajador sin python-docx/pypdf (rc≠0). Se le pasan las rutas de
    # paquetes del propio proceso padre (de confianza), nunca el directorio actual.
    # Sin repetidas: Windows no admite órdenes de más de 32.767 caracteres.
    libs = json.dumps([q for q in dict.fromkeys(sys.path) if q and os.path.isabs(q) and os.path.isdir(q)])
    code = ("import sys,json;sys.path[:0]=[sys.argv[1]]+json.loads(sys.argv[2]);"
            "from app.core.doc_reader import worker_main;raise SystemExit(worker_main(sys.argv[3:]))")
    return [sys.executable, "-I", "-c", code, here, libs, path, flag]


def read_document_isolated(path: str | Path, timeout: float = 30.0, tables: bool = False) -> dict:
    """Lee en un proceso aparte con tiempo y memoria limitados."""
    p = str(path)
    try:
        cp = subprocess.run(_worker_command(p, tables), capture_output=True, text=True, timeout=timeout,
                            stdin=subprocess.DEVNULL, env=__import__("app.platform_support.env", fromlist=["x"]).build_child_env("doc_reader"))
    except subprocess.TimeoutExpired:
        raise DocError("la lectura tardó demasiado y se canceló") from None
    if cp.returncode != 0 or not cp.stdout.strip():
        logging.getLogger(__name__).warning("lector aislado: rc=%s stderr=%s", cp.returncode, (cp.stderr or "")[-400:])
        raise DocError("no se pudo leer el documento (el lector falló)")
    try:
        data = json.loads(cp.stdout.strip().splitlines()[-1])
    except ValueError:
        raise DocError("no se pudo leer el documento (respuesta ilegible del lector)") from None
    if "error" in data:
        raise DocError(data["error"])
    return data["ok"]


def render_pdf_pages(path: str | Path, pages: int = 3, scale: float = 1.4) -> list[bytes]:
    """PDF escaneado → JPEG de las primeras páginas para el modelo de visión (pypdfium2)."""
    try:
        import pypdfium2 as pdfium
    except ImportError:
        raise DocError("falta pypdfium2 para renderizar páginas") from None
    out = []
    pdf = pdfium.PdfDocument(str(path))
    try:
        for i in range(min(pages, len(pdf))):
            img = pdf[i].render(scale=scale).to_pil().convert("RGB")
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=80)
            out.append(buf.getvalue())
    finally:
        pdf.close()
    return out
