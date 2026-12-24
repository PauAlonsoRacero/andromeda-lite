"""Comprueba una presentación: la especificación (SlideSpec, JSON) antes de generarla, o el .pptx ya generado.

Uso: validar_pptx.py <spec.json | archivo.pptx>   ·   validar_pptx.py --self-test
Imprime un JSON con los problemas. Código 0 = se puede entregar, 1 = hay errores, 2 = no se pudo leer. Solo biblioteca estándar.
"""
import json
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

LAYOUTS = {"title", "bullets", "two_columns", "chart", "quote", "section", "image", "table"}
CLAVES = {"layout", "title", "subtitle", "bullets", "left", "right", "chart", "table", "quote", "notes", "image", "image_ref"}
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
EMU = 914400
MAX_TOTAL, MAX_PARTES = 200_000_000, 5000


def abrir_office(ruta, principal):
    """{parte: bytes} de los XML de un archivo de Office. ValueError si está dañado, es desmesurado o trae entidades o macros."""
    try:
        with zipfile.ZipFile(ruta) as z:
            infos = z.infolist()
            if len(infos) > MAX_PARTES or sum(i.file_size for i in infos) > MAX_TOTAL:
                raise ValueError("demasiado grande para revisarlo")
            if z.testzip() is not None:
                raise ValueError("ZIP dañado")
            if any(i.filename.lower().endswith("vbaproject.bin") for i in infos):
                raise ValueError("contiene macros")
            partes = {i.filename: z.read(i) for i in infos if i.filename.endswith((".xml", ".rels"))}
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError) as exc:
        raise ValueError("no es un archivo de Office legible") from exc
    if principal not in partes:
        raise ValueError(f"falta {principal}")
    if any(b"<!DOCTYPE" in p or b"<!ENTITY" in p for p in partes.values()):
        raise ValueError("XML con DOCTYPE o entidades: no se abre")
    return partes


def contraste(a, b):
    def lum(h):
        c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, z = (x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c)
        return 0.2126 * r + 0.7152 * g + 0.0722 * z
    x, y = sorted((lum(a), lum(b)), reverse=True)
    return (x + 0.05) / (y + 0.05)


def revisar_spec(d):
    if not isinstance(d, dict):
        return [("error", "$", "la especificación es un objeto JSON con title y slides")]
    p = [("error", "$", f"campo no permitido «{k}»") for k in d if k not in ("title", "theme", "slides")]
    if not isinstance(d.get("title"), str) or not d["title"].strip():
        p.append(("error", "$.title", "falta el título"))
    tema = {"primary": "#3B5BDB", "background": "#FFFFFF", "text": "#1F2937"}
    if isinstance(d.get("theme"), dict):
        tema.update({k: v for k, v in d["theme"].items() if k in tema})
    malos = [k for k, v in tema.items() if not re.fullmatch(r"#[0-9a-fA-F]{6}", str(v))]
    p += [("error", f"$.theme.{k}", "el color se escribe #RRGGBB") for k in malos]
    if not malos:
        for k, minimo in (("text", 4.5), ("primary", 3.0)):       # los títulos son texto grande: WCAG pide 3
            c = contraste(tema[k], tema["background"])
            if c < minimo:
                p.append(("error", f"$.theme.{k}", f"contraste {c:.1f} con el fondo (mínimo {minimo})"))
    laminas = d.get("slides")
    if not isinstance(laminas, list) or not laminas:
        return [*p, ("error", "$.slides", "falta la lista de diapositivas o está vacía")]
    if len(laminas) > 60:
        p.append(("error", "$.slides", f"{len(laminas)} diapositivas (máximo 60)"))
    seguidas = 0
    for i, s in enumerate(laminas):
        donde = f"$.slides[{i}]"
        if not isinstance(s, dict) or s.get("layout") not in LAYOUTS:
            p.append(("error", donde, "layout desconocido"))
            continue
        lay = s["layout"]
        p += [("error", donde, f"campo no permitido «{k}»") for k in s if k not in CLAVES]
        titulo = s.get("title")
        if not isinstance(titulo, str) or not titulo.strip():
            p.append(("error", donde, "falta el título"))
        elif len(titulo) > 120:
            p.append(("error", donde, "título de más de 120 caracteres"))
        elif len(titulo) > 70:
            p.append(("aviso", donde, "título largo: ocupará más de una línea"))
        for campo, tope, largo in (("bullets", 8, 160), ("left", 6, 140), ("right", 6, 140)):
            v = s.get(campo, [])
            if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                p.append(("error", f"{donde}.{campo}", "debe ser una lista de textos"))
                continue
            if len(v) > tope or any(len(x) > largo for x in v):
                p.append(("error", f"{donde}.{campo}", f"máximo {tope} elementos de {largo} caracteres"))
            elif len(v) > 6 or any(len(x.split()) > 12 for x in v):
                p.append(("aviso", f"{donde}.{campo}", "más de 6 viñetas o de 12 palabras: pasa el detalle a notes"))
        exige = {"bullets": ("bullets",), "two_columns": ("left", "right"), "quote": ("quote",), "table": ("table",), "chart": ("chart",)}.get(lay, ())
        p += [("error", donde, f"layout {lay} sin {c}") for c in exige if not s.get(c)]
        if lay == "image" and not (s.get("image") or s.get("image_ref")):
            p.append(("error", donde, "layout image sin imagen"))
        if lay == "chart" and isinstance(s.get("chart"), dict):
            cats, series = s["chart"].get("categories") or [], s["chart"].get("series") or []
            if not cats or not series:
                p.append(("error", donde, "gráfico sin categorías o sin series"))
            for se in series:
                vals = se.get("values") if isinstance(se, dict) else None
                if not isinstance(vals, list) or len(vals) != len(cats) or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in vals):
                    p.append(("error", donde, f"cada serie necesita {len(cats)} números, uno por categoría"))
            if s["chart"].get("kind") == "pie" and (len(series) > 1 or len(cats) > 4):
                p.append(("aviso", donde, "tarta con más de una serie o de 4 categorías: usa barras"))
        if lay == "table" and isinstance(s.get("table"), dict):
            filas = ([s["table"]["header"]] if s["table"].get("header") else []) + list(s["table"].get("rows") or [])
            if len({len(f) for f in filas}) > 1:
                p.append(("error", donde, "filas de distinto número de columnas"))
        seguidas = seguidas + 1 if lay == "bullets" else 0
        if seguidas == 4:
            p.append(("aviso", donde, "cuatro diapositivas seguidas de viñetas: varía el layout"))
    return p


def revisar_archivo(ruta):
    partes = abrir_office(ruta, "ppt/presentation.xml")
    tam = ET.fromstring(partes["ppt/presentation.xml"]).find(P + "sldSz")
    ancho, alto = int(tam.get("cx")), int(tam.get("cy"))
    laminas = sorted((n for n in partes if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)), key=lambda n: int(re.search(r"\d+", n).group()))
    p = [] if laminas else [("error", "presentación", "no tiene diapositivas")]
    for i, n in enumerate(laminas, 1):
        raiz = ET.fromstring(partes[n])
        if not any((t.text or "").strip() for t in raiz.iter(A + "t")):
            p.append(("aviso", f"diapositiva {i}", "sin texto"))
        for sp in raiz.iter(P + "sp"):
            texto = "\n".join("".join(t.text or "" for t in par.iter(A + "t")) for par in sp.iter(A + "p"))
            off, ext = sp.find(f"{P}spPr/{A}xfrm/{A}off"), sp.find(f"{P}spPr/{A}xfrm/{A}ext")
            if off is None or ext is None:
                continue
            x, y, w, h = int(off.get("x")), int(off.get("y")), int(ext.get("cx")), int(ext.get("cy"))
            if x < 0 or y < 0 or x + w > ancho * 1.01 or y + h > alto * 1.01:
                p.append(("error", f"diapositiva {i}", "un elemento se sale de la diapositiva"))
            tams = [int(e.get("sz")) / 100 for e in sp.iter() if e.get("sz", "").isdigit()]
            if texto.strip() and w and h and tams:
                pt = max(tams)
                por_linea = max(1, int(w / EMU * 72 / (pt * 0.5)))    # ancho medio de un carácter ≈ medio cuerpo
                lineas = sum(max(1, -(-len(ln) // por_linea)) for ln in texto.split("\n"))
                if lineas * pt * 1.2 > h / EMU * 72 * 1.05:
                    p.append(("error", f"diapositiva {i}", f"el texto no cabe en su caja: «{texto[:40]}…»"))
    return p


def self_test():
    bueno = {"title": "T", "slides": [{"layout": "title", "title": "Hola"}, {"layout": "chart", "title": "V", "chart": {
        "kind": "bar", "categories": ["a", "b"], "series": [{"name": "s", "values": [1, 2]}]}}]}
    assert revisar_spec(bueno) == []
    malo = {"title": "T", "theme": {"text": "#EEEEEE"}, "slides": [{"layout": "bullets", "title": "x"}, {"layout": "chart", "title": "V", "chart": {
        "categories": ["a", "b"], "series": [{"name": "s", "values": [1]}]}}]}
    assert len([x for x in revisar_spec(malo) if x[0] == "error"]) == 3, revisar_spec(malo)

def main(argv):
    if argv == ["--self-test"]:
        self_test()
        print("ok")
        return 0
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    ruta = Path(argv[0])
    try:
        crudo = ruta.read_bytes()
    except OSError as exc:
        print(json.dumps({"error": f"no se pudo leer {ruta.name}: {exc.strerror}"}, ensure_ascii=False))
        return 2
    try:
        if crudo[:2] == b"PK":
            res = revisar_archivo(ruta)
        else:
            res = revisar_spec(json.loads(crudo.decode("utf-8-sig")))
    except (ValueError, ET.ParseError, RecursionError) as exc:
        res = [("error", "$", f"no se puede abrir: {exc}")]
    errores = sum(g == "error" for g, _, _ in res)
    print(json.dumps({"valido": not errores, "errores": errores, "avisos": len(res) - errores,
                      "problemas": [{"gravedad": g, "donde": d, "problema": t} for g, d, t in res[:60]]}, ensure_ascii=False, indent=1))
    return 1 if errores else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
