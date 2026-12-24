"""Resume una traza de error de Python, JavaScript/Node o Java. Solo biblioteca estándar; no ejecuta nada.

Uso: analizar_traza.py <archivo con el log o la traza>   ·   analizar_traza.py --self-test
Imprime un JSON: excepciones (la causa primero), dónde mirar (último marco propio, no de librerías) y cuántas veces se repite.
Código 0 = traza encontrada, 1 = no hay ninguna traza reconocible, 2 = no se pudo leer.
"""
import json
import re
import sys
from collections import Counter
from pathlib import Path

LIBRERIAS = re.compile(r"site-packages|dist-packages|node_modules|node:internal|/lib/python\d|\\Lib\\|<frozen|\bjava\.|\bjavax\.|\bsun\.|\bjdk\.")
PY_MARCO = re.compile(r'^\s*File "(.+?)", line (\d+)(?:, in (.+))?$')
PY_ERROR = re.compile(r"^(?:\s*\|\s*)?([A-Za-z_][\w.]*(?:Error|Exception|Warning|Interrupt|Exit|Iteration|Group|NotFound|DoesNotExist|Timeout))(?::\s*(.*))?$")
JS_ERROR = re.compile(r"^(?:Uncaught\s+)?(?:\(in promise\)\s+)?([A-Z]\w*Error|Error)(?:\s*\[[\w-]+\])?:\s*(.*)$")
JS_MARCO = re.compile(r"^\s+at (?:(.+?) \()?(?:file://)?((?:[A-Za-z]:)?[^\s()]+?):(\d+):\d+\)?$")
JV_ERROR = re.compile(r'^(?:Exception in thread ".*?" |Caused by: )?((?:[a-z_]\w*\.)+[A-Z]\w*(?:Exception|Error))(?::\s*(.*))?$')
JV_MARCO = re.compile(r"^\s+at ([\w.$<>]+)\(([\w$]+\.(?:java|kt|scala)):(\d+)\)$")


def analizar(texto):
    errores, marcos, encadenada = [], [], False

    def cerrar(tipo, mensaje, lenguaje, propios):
        errores.append({"tipo": tipo, "mensaje": (mensaje or "").strip()[:400], "lenguaje": lenguaje, "marcos": propios})

    actual = None                                           # en JS y Java los marcos van DESPUÉS del error; en Python, antes
    for ln in texto.splitlines():
        if ln.startswith("Traceback (most recent call last)"):
            marcos, actual = [], None
        elif (m := PY_MARCO.match(ln)):
            marcos.append({"archivo": m.group(1), "linea": int(m.group(2)), "funcion": m.group(3) or ""})
        elif "The above exception was the direct cause" in ln or "During handling of the above exception" in ln:
            encadenada = True
        elif (m := JV_ERROR.match(ln)):
            actual = []
            cerrar(m.group(1), m.group(2), "java", actual)
            encadenada = encadenada or ln.startswith("Caused by:")
        elif marcos and (m := PY_ERROR.match(ln)):
            cerrar(m.group(1), m.group(2), "python", marcos)
            marcos, actual = [], None
        elif (m := JS_ERROR.match(ln)):
            actual = []
            cerrar(m.group(1), m.group(2), "javascript", actual)
        elif actual is not None and (m := JV_MARCO.match(ln)):
            actual.append({"archivo": m.group(2), "linea": int(m.group(3)), "funcion": m.group(1)})
        elif actual is not None and (m := JS_MARCO.match(ln)):
            actual.append({"archivo": m.group(2), "linea": int(m.group(3)), "funcion": m.group(1) or ""})
    # un error de JS sin un solo marco es una línea de log suelta, no una traza
    errores = [e for e in errores if e["marcos"] or e["lenguaje"] == "java"]
    if not errores:
        return {"encontrada": False, "excepciones": []}
    veces = Counter((e["tipo"], e["mensaje"]) for e in errores)
    unicos, vistos = [], set()
    for e in errores:
        k = (e["tipo"], e["mensaje"])
        if k in vistos:
            continue
        vistos.add(k)
        propios = [f for f in e["marcos"] if not LIBRERIAS.search(f["archivo"] + " " + f["funcion"])]
        cerca = (propios[-1] if e["lenguaje"] == "python" else propios[0]) if propios else None
        unicos.append({"tipo": e["tipo"], "mensaje": e["mensaje"], "lenguaje": e["lenguaje"], "veces": veces[k],
                       "mira_aqui": cerca, "marcos_propios": len(propios), "marcos": len(e["marcos"])})
    if encadenada and unicos[0]["lenguaje"] == "java":      # Java escribe la causa al final; Python, al principio
        unicos.reverse()
    return {"encontrada": True, "encadenada": encadenada, "excepciones": unicos}


def self_test():
    py = ('Traceback (most recent call last):\n  File "/app/alta.py", line 8, in alta\n    x["email"]\nKeyError: \'email\'\n\n'
          "During handling of the above exception, another exception occurred:\n\nTraceback (most recent call last):\n"
          '  File "/app/main.py", line 3, in main\n    alta()\n  File "/usr/lib/python3.12/json/x.py", line 1, in f\n    y\nRuntimeError: no se pudo\n')
    r = analizar(py)
    assert r["encadenada"] and [e["tipo"] for e in r["excepciones"]] == ["KeyError", "RuntimeError"], r
    assert r["excepciones"][1]["mira_aqui"]["archivo"] == "/app/main.py"
    js = "TypeError: x is undefined\n    at f (/app/src/a.js:10:5)\n    at g (/app/node_modules/b/i.js:1:1)\n"
    assert analizar(js * 2)["excepciones"][0]["veces"] == 2 and analizar(js)["excepciones"][0]["mira_aqui"]["linea"] == 10
    jv = ("java.lang.RuntimeException: fuera\n\tat com.acme.A.run(A.java:5)\nCaused by: java.io.IOException: dentro\n\tat com.acme.B.leer(B.java:9)\n")
    assert analizar(jv)["excepciones"][0]["tipo"] == "java.io.IOException"
    assert not analizar("todo bien\nError: 3 avisos\n")["encontrada"]


def main(argv):
    if argv == ["--self-test"]:
        self_test()
        print("ok")
        return 0
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        texto = Path(argv[0]).read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        print(json.dumps({"error": f"no se pudo leer {argv[0]}: {exc.strerror}"}, ensure_ascii=False))
        return 2
    r = analizar(texto)
    print(json.dumps(r, ensure_ascii=False, indent=1))
    return 0 if r["encontrada"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
