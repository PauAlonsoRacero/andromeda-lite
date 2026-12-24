"""core/docgen/qa.py — verificación visual y QA de documentos (P27). Todo funciona SIN LibreOffice: si no está, se omite
la vista previa y quedan las comprobaciones programáticas.

  find_office()          soffice/libreoffice en macOS, Windows y Linux (o None)
  render_preview(path)   PDF con `soffice --headless --convert-to pdf` (60 s, perfil temporal AISLADO) + PNG por página (pypdfium2)
  programmatic_checks()  texto que desborda su caja, tablas > 12 columnas, párrafos > 2000, «#####», imágenes sin alt,
                         contraste < 4,5 (WCAG) en el tema de las diapositivas
  vision_review()        solo si hay modelo con visión VERIFICADA: JSON {problemas:[{pagina,tipo,descripcion}]} (≤ 5) para
                         UNA corrección del spec; sin modelo, se omite sin error
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess  # nosec B404 — lista de argumentos fija, sin shell
import sys
import tempfile
from pathlib import Path

from app.docspec.pipeline.validate import validate_output
from app.platform_support.env import build_child_env


def find_office(which=shutil.which, exists=os.path.exists) -> str | None:
    for n in ("soffice", "libreoffice"):
        p = which(n)
        if p:
            return p
    cand = {"darwin": ["/Applications/LibreOffice.app/Contents/MacOS/soffice"],
            "win32": [r"C:\Program Files\LibreOffice\program\soffice.exe", r"C:\Program Files (x86)\LibreOffice\program\soffice.exe"]
            }.get(sys.platform, ["/usr/bin/soffice", "/usr/lib/libreoffice/program/soffice", "/opt/libreoffice/program/soffice"])
    return next((c for c in cand if exists(c)), None)


def render_preview(path: Path, *, office: str | None = None, run=None, max_pages: int = 10, out_dir: Path | None = None) -> list[Path]:
    path = Path(path)
    out_dir = Path(out_dir or tempfile.mkdtemp(prefix="andromeda-preview-"))
    out_dir.mkdir(parents=True, exist_ok=True)
    pdf = path if path.suffix.lower() == ".pdf" else None
    if pdf is None:
        office = office or find_office()
        if not office:
            return []
        perfil = Path(tempfile.mkdtemp(prefix="andromeda-lo-profile-"))
        argv = [office, f"-env:UserInstallation={perfil.as_uri()}", "--headless", "--norestore", "--convert-to", "pdf",
                "--outdir", str(out_dir), str(path)]
        try:
            (run or (lambda a: subprocess.run(a, capture_output=True, timeout=60, env=build_child_env("docspec-qa"))))(argv)  # nosec B603
        except (OSError, subprocess.TimeoutExpired):
            return []
        finally:
            shutil.rmtree(perfil, ignore_errors=True)
        pdf = out_dir / (path.stem + ".pdf")
        if not pdf.exists():
            return []
    pngs = []
    try:
        import pypdfium2 as pdfium
        doc = pdfium.PdfDocument(str(pdf))
        for i in range(min(len(doc), max_pages)):
            img = doc[i].render(scale=1.0).to_pil()
            p = out_dir / f"{path.stem}-p{i + 1}.png"
            img.save(p)
            pngs.append(p)
    except Exception:                                         # noqa: BLE001 — sin miniaturas, seguimos
        return [pdf]
    return [pdf, *pngs]


def office_pdf(path: Path) -> bytes | None:
    """El archivo de Office convertido a PDF, o None sin LibreOffice. Cada llamada usa su propio perfil: pueden ir varias a la vez."""
    with tempfile.TemporaryDirectory(prefix="andromeda-office-") as d:
        r = render_preview(path, max_pages=0, out_dir=Path(d))
        return r[0].read_bytes() if r else None


def _lum(hexc: str) -> float:
    h = hexc.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    f = lambda c: c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4   # noqa: E731
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)


def contrast(a: str, b: str) -> float:
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def programmatic_checks(spec: dict | None, path: Path) -> list[dict]:
    probs = [{"tipo": "archivo", "descripcion": p} for p in validate_output(Path(path))]
    spec = spec or {}
    for b in spec.get("blocks", []):
        if b.get("type") == "table" and max([len(b.get("header") or [])] + [len(r) for r in b.get("rows") or []]) > 12:
            probs.append({"tipo": "tabla", "descripcion": "tabla con más de 12 columnas: no cabe legible en una página"})
        if b.get("type") == "paragraph" and len(b.get("text", "")) > 2000:
            probs.append({"tipo": "texto", "descripcion": "párrafo de más de 2.000 caracteres"})
        if b.get("type") == "image" and not b.get("alt"):
            probs.append({"tipo": "accesibilidad", "descripcion": f"imagen sin texto alternativo: {b.get('path')}"})
    th = spec.get("theme") or {}
    if th.get("text") and th.get("background") and contrast(th["text"], th["background"]) < 4.5:
        probs.append({"tipo": "contraste", "descripcion": f"contraste texto/fondo {contrast(th['text'], th['background']):.2f} < 4,5"})
    if Path(path).suffix.lower() == ".xlsx":
        try:
            from openpyxl import load_workbook
            for ws in load_workbook(str(path)).worksheets:
                for row in ws.iter_rows(values_only=True):
                    if any(isinstance(v, str) and v.startswith("#####") for v in row):
                        probs.append({"tipo": "celda", "descripcion": f"«#####» en {ws.title}: columna demasiado estrecha"})
                        break
        except Exception:                                     # noqa: BLE001
            pass
    for i, s in enumerate(spec.get("slides", []), 1):
        n = sum(len(x) for x in s.get("bullets", []) + s.get("left", []) + s.get("right", []))
        if n > 700:
            probs.append({"tipo": "diapositiva", "pagina": i, "descripcion": f"{n} caracteres en una diapositiva: desborda"})
    return probs


VISION_SCHEMA = {"type": "object", "properties": {"problemas": {"type": "array", "maxItems": 5, "items": {"type": "object", "properties": {
    "pagina": {"type": "integer"}, "tipo": {"type": "string"}, "descripcion": {"type": "string"}}, "required": ["pagina", "tipo", "descripcion"]}}},
    "required": ["problemas"]}


async def vision_review(pngs: list[Path], model, *, vision_verified: bool) -> list[dict]:
    """`model(messages, options)` con imágenes en base64. Sin visión verificada (P22) → [] sin error."""
    if not vision_verified or model is None or not pngs:
        return []
    import base64
    imgs = [base64.b64encode(Path(p).read_bytes()).decode() for p in pngs if Path(p).suffix == ".png"][:5]
    if not imgs:
        return []
    r = await model([{"role": "user", "content": "Revisa estas páginas y devuelve como mucho 5 problemas visuales (texto cortado, "
                      "solapes, contraste, tablas ilegibles).", "images": imgs}], {"format": VISION_SCHEMA, "temperature": 0})
    try:
        d = json.loads(r.get("content", "") if isinstance(r, dict) else getattr(r, "content", ""))
        return [p for p in d.get("problemas", []) if isinstance(p, dict)][:5]
    except (ValueError, AttributeError):
        return []
