"""Comprueba una hoja de cálculo: la especificación (SheetSpec, JSON) antes de generarla, o el .xlsx ya generado.

Uso: validar_xlsx.py <spec.json | archivo.xlsx>   ·   validar_xlsx.py --self-test
Imprime un JSON con los problemas. Código 0 = se puede entregar, 1 = hay errores, 2 = no se pudo leer. Solo biblioteca estándar.
No calcula las fórmulas: comprueba que se admiten, que apuntan a celdas con datos y que no se incluyen a sí mismas.
"""
import json
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

ADMITIDAS = re.compile(r"=(SUM|SUMA|AVERAGE|PROMEDIO|MIN|MAX|COUNT|CONTAR)\(([A-Z]{1,3})(\d{1,6})(?::([A-Z]{1,3})(\d{1,6}))?\)", re.I)
REF = re.compile(r"(?<![A-Za-z0-9_!'])\$?([A-Z]{1,3})\$?(\d{1,7})(?::\$?([A-Z]{1,3})\$?(\d{1,7}))?(?![A-Za-z0-9_(])")
S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
CLAVES = {"name", "header", "rows", "formats", "freeze_header", "chart"}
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


def col(letras):
    n = 0
    for c in letras.upper():
        n = n * 26 + ord(c) - 64
    return n


def tipo(v):
    if v is None or v == "" or isinstance(v, dict):
        return None
    return "número" if isinstance(v, (int, float)) and not isinstance(v, bool) else "texto"


def revisar_spec(d):
    hojas = d.get("sheets") if isinstance(d, dict) else None
    if not isinstance(hojas, list) or not hojas:
        return [("error", "$.sheets", "falta la lista de hojas o está vacía")]
    p, nombres = [("error", "$", f"campo no permitido «{k}»") for k in d if k != "sheets"], set()
    for h, hoja in enumerate(hojas):
        donde = f"$.sheets[{h}]"
        if not isinstance(hoja, dict):
            p.append(("error", donde, "cada hoja es un objeto"))
            continue
        p += [("error", donde, f"campo no permitido «{k}»") for k in hoja if k not in CLAVES]
        nombre = hoja.get("name")
        if not isinstance(nombre, str) or not re.fullmatch(r"[^\[\]:*?/\\]{1,31}", nombre):
            p.append(("error", donde, "nombre de hoja de 1 a 31 caracteres sin []:*?/\\"))
        elif nombre.lower() in nombres:
            p.append(("error", donde, f"hay dos hojas «{nombre}»"))
        nombres.add(str(nombre).lower())
        cab, filas = hoja.get("header") or [], hoja.get("rows")
        if not isinstance(filas, list) or not filas or not all(isinstance(f, list) for f in filas):
            p.append(("error", donde, "hoja sin filas"))
            continue
        ancho = max(len(cab), *(len(f) for f in filas))
        if ancho > 50:
            p.append(("error", donde, f"{ancho} columnas (máximo 50)"))
        base = 2 if cab else 1                                    # primera fila de datos en la hoja
        if cab:
            p += [("error", f"{donde}.rows[{j}]", f"{len(f)} columnas y la cabecera tiene {len(cab)}") for j, f in enumerate(filas) if len(f) != len(cab)]
        total = base + len(filas) - 1
        for j, f in enumerate(filas):
            for k, v in enumerate(f):
                celda = f"{donde}.rows[{j}][{k}]"
                if isinstance(v, str) and v.startswith("="):
                    p.append(("error", celda, 'fórmula escrita como texto: usa {"formula": "=…"}'))
                elif isinstance(v, str) and re.fullmatch(r"[-+]?[\d.,]+\s*(€|\$|%|£)", v.strip()):
                    p.append(("error", celda, f"«{v}» es un número con unidad: escribe el número y pon la unidad en formats"))
                elif isinstance(v, dict):
                    m = ADMITIDAS.fullmatch(str(v.get("formula", "")).strip())
                    if not m:
                        p.append(("error", celda, "fórmula no admitida: SUM, AVERAGE, MIN, MAX o COUNT sobre una celda o un rango"))
                        continue
                    c1, f1 = col(m.group(2)), int(m.group(3))
                    c2, f2 = col(m.group(4) or m.group(2)), int(m.group(5) or m.group(3))
                    if c1 <= k + 1 <= c2 and f1 <= base + j <= f2:
                        p.append(("error", celda, "la fórmula se incluye a sí misma"))
                    if f1 > f2 or c1 > c2 or f1 < 1 or f2 > total or c2 > ancho:
                        p.append(("error", celda, f"el rango se sale de los datos (filas {base}–{total}, {ancho} columnas)"))
        for k in range(ancho):
            tipos = {t for f in filas if k < len(f) and (t := tipo(f[k]))}
            if len(tipos) > 1:
                p.append(("aviso", f"{donde} columna {k + 1}", "mezcla números y texto"))
        g = hoja.get("chart")
        if isinstance(g, dict):
            usadas = [g.get("x_col", 1), *(g.get("y_cols") or [2])]
            if any(not isinstance(c, int) or not 1 <= c <= ancho for c in usadas):
                p.append(("error", f"{donde}.chart", f"columnas fuera de la tabla (1–{ancho})"))
            elif any(all(tipo(f[c - 1]) != "número" for f in filas if c <= len(f)) for c in usadas[1:]):
                p.append(("error", f"{donde}.chart", "la serie del gráfico no tiene números"))
    return p


def revisar_archivo(ruta):
    partes = abrir_office(ruta, "xl/workbook.xml")
    hojas = sorted((n for n in partes if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)), key=lambda n: int(re.search(r"\d+", n).group()))
    nombres = [e.get("name") for e in ET.fromstring(partes["xl/workbook.xml"]).iter(S + "sheet")]
    p = [] if hojas else [("error", "libro", "no tiene hojas")]
    for i, n in enumerate(hojas):
        donde = nombres[i] if len(nombres) == len(hojas) else f"hoja {i + 1}"
        celdas, formulas = set(), []
        for c in ET.fromstring(partes[n]).iter(S + "c"):
            m = re.fullmatch(r"([A-Z]+)(\d+)", c.get("r", ""))
            v, f = c.find(S + "v"), c.find(S + "f")
            if not m or (v is None and f is None and c.find(S + "is") is None):
                continue
            pos = (col(m.group(1)), int(m.group(2)))
            celdas.add(pos)
            if c.get("t") == "e":
                p.append(("error", f"{donde}!{c.get('r')}", f"error de cálculo {v.text if v is not None else ''}"))
            if f is not None and f.text:
                formulas.append((c.get("r"), pos, f.text))
        if not celdas:
            p.append(("error", donde, "hoja vacía"))
        for celda, (cx, fy), texto in formulas:
            if "#REF!" in texto:
                p.append(("error", f"{donde}!{celda}", "la fórmula apunta a una celda borrada (#REF!)"))
            for m in REF.finditer(re.sub(r'"[^"]*"', '""', texto)):
                c1, f1 = col(m.group(1)), int(m.group(2))
                c2, f2 = col(m.group(3) or m.group(1)), int(m.group(4) or m.group(2))
                if c1 <= cx <= c2 and f1 <= fy <= f2:
                    p.append(("error", f"{donde}!{celda}", "la fórmula se incluye a sí misma"))
                elif not any(c1 <= x <= c2 and f1 <= y <= f2 for x, y in celdas):
                    p.append(("aviso", f"{donde}!{celda}", f"«{m.group(0)}» no tiene datos"))
    return p


def self_test():
    def hoja(*filas, **mas):
        return {"sheets": [{"name": "H", "header": ["a", "b"], "rows": list(filas), **mas}]}
    assert revisar_spec(hoja(["x", 1], ["y", 2], ["Total", {"formula": "=SUM(B2:B3)"}], chart={"x_col": 1, "y_cols": [2]})) == []
    malo = hoja(["x", "12 €"], ["y", "=SUM(B2)"], ["Total", {"formula": "=SUM(B2:B4)"}], ["z", {"formula": "=VLOOKUP(A1)"}], ["w"], chart={"y_cols": [5]})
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
