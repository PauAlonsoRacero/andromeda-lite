"""Señales mecánicas en un diff unificado o en archivos de código. Solo biblioteca estándar; no ejecuta lo que lee.

Uso: revisar_diff.py <archivo.diff | archivo de código> [...]   ·   revisar_diff.py --self-test
Imprime un JSON con los hallazgos. Código 0 = sin hallazgos altos, 1 = hay alguno alto, 2 = no se pudo leer.
Un hallazgo es un sitio donde mirar, no un veredicto. En un diff solo se miran las líneas añadidas, con su número en el archivo nuevo.
"""
import ast
import json
import re
import sys
from pathlib import Path

REGLAS = [
    ("secreto", "alta", re.compile(r"""(?i)\b\w*(api_?key|secret|passw(or)?d|token|contrase\w+)\w*\s*[:=]\s*["'][^"'\s{}$<>]{8,}["']"""),
     "posible credencial escrita en el código"),
    ("sql-concatenado", "alta", re.compile(r"""(?i)(execute|query|raw)\w*\(\s*(f["']|["'][^"']*\b(select|insert|update|delete)\b[^"']*["']\s*(%|\+|\.format))"""),
     "SQL construido con texto: usa parámetros"),
    ("orden-por-shell", "alta", re.compile(r"shell\s*=\s*True|\bos\.(system|popen)\b"), "orden pasada por la shell: usa una lista de argumentos"),
    ("codigo-dinamico", "alta", re.compile(r"(?<![\w.])(eval|exec)\((?!\s*\))"), "ejecuta texto como código"),
    ("tls-desactivado", "alta", re.compile(r"verify\s*=\s*False|rejectUnauthorized\s*:\s*false"), "desactiva la comprobación del certificado"),
    ("conflicto", "alta", re.compile(r"^(<{7}|>{7})( |$)|^={7}$"), "marca de conflicto sin resolver"),
    ("html-sin-escapar", "media", re.compile(r"\.innerHTML\s*=|dangerouslySetInnerHTML|\bv-html\b"), "HTML insertado sin escapar"),
    ("error-silenciado", "media", re.compile(r"except[^:]*:\s*pass\b|catch\s*(\([^)]*\))?\s*\{\s*\}"), "el error se traga sin dejar rastro"),
    ("depuracion", "baja", re.compile(r"\bconsole\.log\(|\bdebugger\b|\bbreakpoint\(\)|\bpdb\.set_trace"), "resto de depuración"),
]
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
ORDEN = {"alta": 0, "media": 1, "baja": 2}


def lineas_de_diff(texto):
    """[(archivo, nº de línea nuevo, texto)] de las líneas añadidas, y los archivos tocados."""
    fuera, archivos, actual, n, quedan = [], [], None, 0, 0
    for ln in texto.splitlines():
        if quedan <= 0 and ln.startswith("+++ "):
            actual = re.sub(r"^b/", "", ln[4:].split("\t")[0].strip())
            if actual != "/dev/null":
                archivos.append(actual)
            continue
        if (m := HUNK.match(ln)):
            n, quedan = int(m.group(1)), int(m.group(2) or 1)
            continue
        if quedan <= 0 or actual is None:
            continue
        if ln.startswith("+"):
            fuera.append((actual, n, ln[1:]))
        if not ln.startswith(("-", "\\")):
            n, quedan = n + 1, quedan - 1
    return fuera, archivos


def de_python(archivo, texto):
    """Lo que solo se ve con el árbol: sintaxis, argumentos por defecto mutables, except desnudo."""
    try:
        arbol = ast.parse(texto)
    except SyntaxError as exc:
        return [(archivo, exc.lineno or 0, "sintaxis", "alta", f"no compila: {exc.msg}")]
    out = []
    for nodo in ast.walk(arbol):
        if isinstance(nodo, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for d in [*nodo.args.defaults, *[x for x in nodo.args.kw_defaults if x]]:
                if isinstance(d, (ast.List, ast.Dict, ast.Set)):
                    out.append((archivo, d.lineno, "defecto-mutable", "media", f"«{nodo.name}» comparte ese valor entre llamadas"))
        elif isinstance(nodo, ast.ExceptHandler) and nodo.type is None:
            out.append((archivo, nodo.lineno, "except-desnudo", "media", "captura también KeyboardInterrupt y SystemExit"))
    return out


def es_prueba(a):
    return re.search(r"(^|/)(tests?|spec|__tests__)/|(^|/)test_|[._](test|spec)\.\w+$", a) is not None


def revisar(nombre, texto):
    avisos, hall = [], []
    if re.search(r"(?m)^@@ -\d+(,\d+)? \+\d+(,\d+)? @@", texto):
        filas, archivos = lineas_de_diff(texto)
        codigo = [a for a in archivos if re.search(r"\.(py|js|jsx|ts|tsx|go|rs|java|rb|php|cs|kt|swift)$", a)]
        if codigo and not any(es_prueba(a) for a in archivos):
            avisos.append("el cambio toca código y ningún archivo de pruebas")
    else:
        archivos = [nombre]
        filas = [(nombre, i, ln) for i, ln in enumerate(texto.splitlines(), 1)]
        if nombre.endswith(".py"):
            hall += de_python(nombre, texto)
    for archivo, n, ln in filas:
        hall += [(archivo, n, r, g, m) for r, g, rx, m in REGLAS if rx.search(ln)]
    hall.sort(key=lambda h: (ORDEN[h[3]], h[0], h[1]))
    return {"archivos": archivos, "lineas_revisadas": len(filas), "avisos": avisos,
            "hallazgos": [{"archivo": a, "linea": n, "regla": r, "gravedad": g, "motivo": m} for a, n, r, g, m in hall]}


def self_test():
    diff = ("--- a/app.py\n+++ b/app.py\n@@ -1,2 +1,4 @@\n import os\n-x = 1\n+x = 2\n+get(u, verify=False)\n"
            '+cur.execute(f"select * from t where id={i}")\n')
    r = revisar("c.diff", diff)
    assert [(h["linea"], h["regla"]) for h in r["hallazgos"]] == [(3, "tls-desactivado"), (4, "sql-concatenado")], r
    assert r["avisos"] and not revisar("ok.py", "def f(a=None):\n    return a or []\n")["hallazgos"]
    assert revisar("m.py", "def f(a=[]):\n    return a\n")["hallazgos"][0]["regla"] == "defecto-mutable"
    assert revisar("r.py", "def f(:\n")["hallazgos"][0]["regla"] == "sintaxis"


def main(argv):
    if argv == ["--self-test"]:
        self_test()
        print("ok")
        return 0
    if not argv:
        print(__doc__, file=sys.stderr)
        return 2
    res = []
    for a in argv:
        try:
            res.append(revisar(Path(a).name, Path(a).read_text(encoding="utf-8", errors="replace")))
        except OSError as exc:
            print(json.dumps({"error": f"no se pudo leer {a}: {exc.strerror}"}, ensure_ascii=False))
            return 2
    print(json.dumps(res[0] if len(res) == 1 else res, ensure_ascii=False, indent=1))
    return 1 if any(h["gravedad"] == "alta" for r in res for h in r["hallazgos"]) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
