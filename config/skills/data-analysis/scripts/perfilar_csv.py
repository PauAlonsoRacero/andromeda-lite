"""Perfil determinista de un CSV o TSV: filas, vacíos, duplicados, tipos y estadísticos. Solo biblioteca estándar.

Uso: perfilar_csv.py <datos.csv> [--clave columna]   ·   perfilar_csv.py --self-test
Imprime un JSON. Código 0 = sin avisos, 1 = hay avisos que mirar antes de concluir, 2 = no se pudo leer.
Reconoce coma, punto y coma, tabulador y barra; decimales con punto o con coma. Los valores que no son número no se descartan en silencio.
"""
import csv
import io
import json
import re
import statistics as st
import sys
from collections import Counter
from pathlib import Path

VACIOS = {"", "na", "n/a", "nan", "null", "none", "-"}
FECHA = re.compile(r"^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}.*)?$|^\d{1,2}/\d{1,2}/\d{4}$")
MAX_FILAS = 1_000_000


def numero(v):
    """float o None. «1.234,56» y «1,234.56» se entienden; «1.234» a secas se lee como decimal (y se avisa en la columna)."""
    s = re.sub(r"[\s\u00a0€$£%]", "", v)
    if not re.fullmatch(r"[+-]?[\d.,]*\d[\d.,]*(?:[eE][+-]?\d+)?", s):
        return None
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif s.count(",") == 1:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def r(x):
    return round(x, 6)


def perfil(texto, clave=None):
    texto = texto.lstrip("\ufeff")
    cabecera = texto.split("\n", 1)[0]
    sep = max(",;\t|", key=cabecera.count)
    filas = list(csv.reader(io.StringIO(texto), delimiter=sep))
    if not filas or not any(c.strip() for c in filas[0]):
        return {"error": "no hay cabecera"}
    cab = [c.strip() or f"columna_{i}" for i, c in enumerate(filas[0], 1)]
    datos = [f for f in filas[1:MAX_FILAS + 1] if any(c.strip() for c in f)]
    avisos = []
    if len(set(cab)) != len(cab):
        avisos.append("hay columnas con el mismo nombre")
    rotas = sum(len(f) != len(cab) for f in datos)
    if rotas:
        avisos.append(f"{rotas} filas no tienen {len(cab)} columnas")
    dup = sum(n - 1 for n in Counter(tuple(f) for f in datos).values())
    if dup:
        avisos.append(f"{dup} filas repetidas exactamente")
    if clave is not None:
        if clave not in cab:
            return {"error": f"no existe la columna «{clave}»"}
        i = cab.index(clave)
        rep = sum(n - 1 for n in Counter(f[i].strip() for f in datos if i < len(f)).values())
        if rep:
            avisos.append(f"la clave «{clave}» se repite {rep} veces")
    if 0 < len(datos) < 30:
        avisos.append(f"muestra pequeña ({len(datos)} filas): las diferencias pueden ser ruido")
    cols = []
    for i, nombre in enumerate(cab):
        vals = [f[i].strip() if i < len(f) else "" for f in datos]
        llenos = [v for v in vals if v.lower() not in VACIOS]
        nums = [x for x in map(numero, llenos) if x is not None]
        c = {"columna": nombre, "vacios": len(vals) - len(llenos), "distintos": len(set(llenos))}
        if llenos and all(FECHA.match(v) for v in llenos):
            c["tipo"] = "fecha"
            if all(v[:4].isdigit() for v in llenos):
                c["desde"], c["hasta"] = min(llenos), max(llenos)
        elif nums and len(nums) >= 0.8 * len(llenos):
            c["tipo"] = "numero"
            if len(nums) < len(llenos):
                c["no_numericos"] = sorted({v for v in llenos if numero(v) is None})[:5]
                avisos.append(f"«{nombre}»: {len(llenos) - len(nums)} valores no son números y no entran en las cifras")
            if len(llenos) > 1 and all(re.fullmatch(r"\d{1,3}[.,]\d{3}", v) for v in llenos):
                avisos.append(f"«{nombre}»: «{llenos[0]}» puede ser miles o decimales; se ha leído como decimal")
            c.update(n=len(nums), suma=r(sum(nums)), media=r(st.fmean(nums)), mediana=r(st.median(nums)), min=r(min(nums)), max=r(max(nums)))
            if len(nums) >= 2:
                c["desviacion"] = r(st.stdev(nums))
            if len(nums) >= 4:
                q1, _, q3 = st.quantiles(nums, n=4, method="inclusive")
                fuera = [x for x in nums if x < q1 - 1.5 * (q3 - q1) or x > q3 + 1.5 * (q3 - q1)]
                c.update(q1=r(q1), q3=r(q3), atipicos=len(fuera))
                if fuera:
                    avisos.append(f"«{nombre}»: {len(fuera)} valores atípicos; compara media ({c['media']}) y mediana ({c['mediana']})")
        else:
            c["tipo"] = "texto" if llenos else "vacia"
            c["frecuentes"] = Counter(llenos).most_common(5)
        if c["vacios"]:
            avisos.append(f"«{nombre}»: {c['vacios']} vacíos de {len(vals)}")
        cols.append(c)
    return {"filas": len(datos), "columnas": len(cab), "separador": sep, "duplicadas": dup, "avisos": avisos, "detalle": cols}


def self_test():
    p = perfil("tienda;ventas;fecha\nA;1.000,50;2026-01-01\nB;10;2026-01-02\nB;10;2026-01-02\nC;;2026-01-03\nD;11;2026-01-04\nE;12;2026-01-05\n", "tienda")
    v = p["detalle"][1]
    assert p["filas"] == 6 and p["duplicadas"] == 1 and v["vacios"] == 1 and v["mediana"] == 11 and v["max"] == 1000.5, p
    assert v["atipicos"] == 1 and p["detalle"][2]["tipo"] == "fecha" and any("clave" in a for a in p["avisos"])
    assert "error" in perfil("") and numero("abc") is None and numero("1,234.5") == 1234.5


def main(argv):
    if argv == ["--self-test"]:
        self_test()
        print("ok")
        return 0
    clave = None
    if "--clave" in argv[:-1]:
        i = argv.index("--clave")
        clave, argv = argv[i + 1], argv[:i] + argv[i + 2:]
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        crudo = Path(argv[0]).read_bytes()
    except OSError as exc:
        print(json.dumps({"error": f"no se pudo leer {argv[0]}: {exc.strerror}"}, ensure_ascii=False))
        return 2
    try:
        texto = crudo.decode("utf-8")
    except UnicodeDecodeError:
        texto = crudo.decode("cp1252", "replace")
    p = perfil(texto, clave)
    print(json.dumps(p, ensure_ascii=False, indent=1))
    return 2 if "error" in p else 1 if p["avisos"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
