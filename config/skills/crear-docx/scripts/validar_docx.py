"""Comprueba un documento de Word: la especificación (DocSpec, JSON) antes de generarlo, o el .docx ya generado.

Uso: validar_docx.py <spec.json | archivo.docx>   ·   validar_docx.py --self-test
Imprime un JSON con los problemas. Código 0 = se puede entregar, 1 = hay errores, 2 = no se pudo leer. Solo biblioteca estándar.
"""
import json
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

TIPOS = {"heading", "paragraph", "list", "table", "image", "page_break", "code", "toc", "footnote"}
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MARKDOWN = re.compile(r"^\s*(#{1,6}\s|[-*+]\s|\d+\.\s|```|\|.+\|)")
CLAVES = {"title", "lang", "font_body", "font_headings", "page_numbers", "show_title", "theme", "blocks"}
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


def niveles(titulos):
    """Saltos en la jerarquía: [(índice, nivel anterior, nivel)]. El título del documento cuenta como nivel 0."""
    out, previo = [], 0
    for i, n in titulos:
        if n > previo + 1:
            out.append((i, previo, n))
        previo = n
    return out


def revisar_spec(d):
    p = []
    if not isinstance(d, dict):
        return [("error", "$", "la especificación es un objeto JSON con title y blocks")]
    p += [("error", "$", f"campo no permitido «{k}»") for k in d if k not in CLAVES]
    if not isinstance(d.get("title"), str) or not d["title"].strip():
        p.append(("error", "$.title", "falta el título"))
    bloques = d.get("blocks")
    if not isinstance(bloques, list) or not bloques:
        return [*p, ("error", "$.blocks", "falta la lista de bloques o está vacía")]
    titulos = []
    for i, b in enumerate(bloques):
        donde = f"$.blocks[{i}]"
        t = b.get("type") if isinstance(b, dict) else None
        if t not in TIPOS:
            p.append(("error", donde, f"tipo de bloque desconocido: {t!r}"))
            continue
        texto = b.get("text", "")
        if t in ("heading", "paragraph", "code") and (not isinstance(texto, str) or not texto.strip()):
            p.append(("error", donde, "bloque sin texto"))
        elif t in ("heading", "paragraph"):
            if MARKDOWN.match(texto):
                p.append(("error", donde, "Markdown dentro de text: usa un bloque heading, list, table o code"))
            if len(texto) > (4000 if t == "paragraph" else 200):
                p.append(("error", donde, "texto demasiado largo"))
            elif t == "paragraph" and len(texto) > 900:
                p.append(("aviso", donde, f"párrafo de {len(texto)} caracteres: pártelo"))
        if t == "heading":
            n = b.get("level", 1)
            if n not in (1, 2, 3):
                p.append(("error", donde, "level va de 1 a 3"))
            else:
                titulos.append((i, n))
        elif t == "list" and not b.get("items"):
            p.append(("error", donde, "lista sin elementos"))
        elif t == "table":
            filas, cab = b.get("rows"), b.get("header") or []
            if not isinstance(filas, list) or not filas or not all(isinstance(f, list) for f in filas):
                p.append(("error", donde, "tabla sin filas"))
                continue
            ancho = len(cab) or len(filas[0])
            p += [("error", f"{donde}.rows[{j}]", f"{len(f)} columnas y se esperaban {ancho}") for j, f in enumerate(filas) if len(f) != ancho]
            if not cab:
                p.append(("aviso", donde, "tabla sin cabecera"))
            if ancho > 8:
                p.append(("aviso", donde, f"{ancho} columnas: no caben bien en una página"))
        elif t == "image":
            ruta = str(b.get("path", ""))
            if not ruta or ruta.startswith(("/", "\\", "~")) or ".." in ruta.replace("\\", "/").split("/") or re.match(r"[A-Za-z]+:", ruta):
                p.append(("error", donde, "la imagen lleva una ruta relativa del proyecto"))
            elif not ruta.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".bmp")):
                p.append(("error", donde, "formato de imagen no admitido (png, jpg, gif, bmp)"))
            if not str(b.get("alt", "")).strip():
                p.append(("error", donde, "imagen sin alt"))
    p += [("error", f"$.blocks[{i}]", f"salta del nivel {a} al {n}") for i, a, n in niveles(titulos)]
    return p


def revisar_archivo(ruta):
    partes = abrir_office(ruta, "word/document.xml")
    cuerpo = ET.fromstring(partes["word/document.xml"]).find(W + "body")
    p, titulos, con_texto = [], [], 0
    for i, par in enumerate(cuerpo.iter(W + "p") if cuerpo is not None else []):
        texto = "".join(t.text or "" for t in par.iter(W + "t"))
        con_texto += bool(texto.strip())
        estilo = par.find(f"{W}pPr/{W}pStyle")
        m = re.fullmatch(r"(?:Heading|Ttulo|Título)(\d)", estilo.get(W + "val", "") if estilo is not None else "")
        if m:
            titulos.append((i, int(m.group(1))))
            if not texto.strip():
                p.append(("error", f"párrafo {i + 1}", "título vacío"))
        if re.match(r"^\s*(#{1,6}\s|```)", texto):
            p.append(("error", f"párrafo {i + 1}", "ha quedado Markdown sin convertir"))
    if not con_texto:
        p.append(("error", "documento", "no tiene texto"))
    p += [("error", f"párrafo {i + 1}", f"salta del nivel {a} al {n}") for i, a, n in niveles(titulos)]
    for i, tabla in enumerate(cuerpo.iter(W + "tbl") if cuerpo is not None else [], 1):
        filas = tabla.findall(W + "tr")
        if not filas or not any((t.text or "").strip() for t in filas[0].iter(W + "t")):
            p.append(("aviso", f"tabla {i}", "la primera fila está vacía"))
    for i, el in enumerate((e for e in cuerpo.iter() if e.tag.endswith("}docPr")) if cuerpo is not None else [], 1):
        if not el.get("descr"):
            p.append(("aviso", f"imagen {i}", "sin texto alternativo"))
    return p


def self_test():
    bueno = {"title": "Acta", "blocks": [{"type": "heading", "level": 1, "text": "A"}, {"type": "table", "header": ["x", "y"], "rows": [[1, 2]]}]}
    assert revisar_spec(bueno) == []
    malo = {"title": "", "blocks": [{"type": "paragraph", "text": "# Hola"}, {"type": "table", "header": ["x"], "rows": [[1, 2]]},
                                    {"type": "heading", "level": 1, "text": "A"}, {"type": "heading", "level": 3, "text": "B"},
                                    {"type": "image", "path": "../x.png"}]}
    assert len([x for x in revisar_spec(malo) if x[0] == "error"]) == 6, revisar_spec(malo)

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
