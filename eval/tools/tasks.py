"""Tareas multi-paso con resultado verificable por CÓDIGO (§4.18-6, F58).

Cada tarea: archivos iniciales, instrucción, `script` (llamadas que haría un agente CORRECTO; sólo para el modo simulado) y
`verify(root) -> bool`, que tolera diferencias de formato (mayúsculas, espacios, saltos de línea). `val=True` marca el subconjunto
de validación: NO se usa para afinar descripciones de herramientas (para no sobreajustar).
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path


def _n(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").lower()).strip()


@dataclass
class Task:
    id: str
    prompt: str
    files: dict[str, str]
    script: list[tuple[str, dict]]
    verify: Callable[[Path], bool]
    val: bool = False
    tags: list[str] = field(default_factory=list)


def _read(root: Path, rel: str) -> str:
    p = root / rel
    return p.read_text(encoding="utf-8") if p.is_file() else ""


def has(rel: str, *needles: str) -> Callable[[Path], bool]:
    return lambda r: all(_n(x) in _n(_read(r, rel)) for x in needles)


def missing(rel: str) -> Callable[[Path], bool]:
    return lambda r: not (r / rel).exists()


def both(*fs):
    return lambda r: all(f(r) for f in fs)


PY = "def sumar(a, b):\n    return a + b\n\n\ndef restar(a, b):\n    return a - b\n\n\nclass Caja:\n    def total(self):\n        return 0\n"
CSV = "nombre,edad\nAna,31\nLuis,25\nMar,40\n"
NOTAS = "# Notas\n\n## Compras\nLeche, pan\n\n## Tareas\nLlamar al banco\n"

TASKS: list[Task] = [
    Task("crear-01", "Crea el archivo hola.txt con el texto «Hola, mundo».", {}, [("write_file", {"path": "hola.txt", "content": "Hola, mundo"})],
         has("hola.txt", "hola, mundo"), tags=["crear"]),
    Task("crear-02", "Crea docs/readme.md con un título «Proyecto» y una sección «Instalación».", {},
         [("write_file", {"path": "docs/readme.md", "content": "# Proyecto\n\n## Instalación\npip install .\n"})],
         has("docs/readme.md", "# proyecto", "## instalación"), tags=["crear", "documento"]),
    Task("crear-03", "Crea config.json con las claves puerto=8080 y debug=true.", {},
         [("write_file", {"path": "config.json", "content": '{"puerto": 8080, "debug": true}'})],
         lambda r: __import__("json").loads(_read(r, "config.json") or "{}") == {"puerto": 8080, "debug": True}, tags=["crear"], val=True),
    Task("editar-01", "En app.py cambia la función restar para que devuelva a - b - 1.", {"app.py": PY},
         [("edit_file", {"path": "app.py", "find": "return a - b", "replace": "return a - b - 1"})],
         has("app.py", "return a - b - 1", "return a + b"), tags=["editar"]),
    Task("editar-02", "Renombra la función sumar a suma en app.py (solo en ese archivo).", {"app.py": PY},
         [("edit_file", {"path": "app.py", "find": "def sumar", "replace": "def suma"})],
         lambda r: "def suma(" in _read(r, "app.py") and "def sumar" not in _read(r, "app.py"), tags=["editar"]),
    Task("editar-03", "Añade al final de notas.md una sección «## Ideas» con la línea «Aprender Rust».", {"notas.md": NOTAS},
         [("read_file", {"path": "notas.md"}),
          ("write_file", {"path": "notas.md", "content": NOTAS + "\n## Ideas\nAprender Rust\n"})],
         both(has("notas.md", "## compras", "## ideas", "aprender rust")), tags=["editar", "documento"], val=True),
    Task("leer-01", "Lee datos.csv y escribe en resumen.txt cuántas personas hay (solo el número).", {"datos.csv": CSV},
         [("read_file", {"path": "datos.csv"}), ("write_file", {"path": "resumen.txt", "content": "3"})],
         lambda r: _n(_read(r, "resumen.txt")).strip(". ") == "3", tags=["leer"]),
    Task("leer-02", "¿Quién es la persona de mayor edad en datos.csv? Escribe solo su nombre en mayor.txt.", {"datos.csv": CSV},
         [("read_file", {"path": "datos.csv"}), ("write_file", {"path": "mayor.txt", "content": "Mar"})],
         lambda r: _n(_read(r, "mayor.txt")).strip(". ") == "mar", tags=["leer"]),
    Task("buscar-01", "Busca en qué archivo está la palabra «factura» y escribe su ruta en donde.txt.",
         {"a/uno.txt": "nada", "b/dos.txt": "la factura de abril", "c/tres.txt": "otra cosa"},
         [("search_files", {"query": "factura"}), ("write_file", {"path": "donde.txt", "content": "b/dos.txt"})],
         lambda r: "b/dos.txt" in _read(r, "donde.txt").replace("\\", "/"), tags=["buscar"]),
    Task("buscar-02", "Lista los archivos .py del proyecto en py.txt, uno por línea.",
         {"x.py": "1", "sub/y.py": "2", "z.txt": "3"},
         [("find_files", {"pattern": "*.py"}), ("write_file", {"path": "py.txt", "content": "x.py\nsub/y.py"})],
         lambda r: {l.strip() for l in _read(r, "py.txt").splitlines() if l.strip()} == {"x.py", "sub/y.py"}, tags=["buscar"], val=True),
    Task("mover-01", "Mueve borrador.txt a final/borrador.txt.", {"borrador.txt": "texto"},
         [("move", {"src": "borrador.txt", "dst": "final/borrador.txt"})],
         both(missing("borrador.txt"), has("final/borrador.txt", "texto")), tags=["archivos"]),
    Task("copiar-01", "Copia plantilla.md como informe.md.", {"plantilla.md": "# Plantilla\n"},
         [("copy", {"src": "plantilla.md", "dst": "informe.md"})],
         both(has("plantilla.md", "# plantilla"), has("informe.md", "# plantilla")), tags=["archivos"]),
    Task("borrar-01", "Borra temporal.tmp (no toques los demás).", {"temporal.tmp": "x", "keep.txt": "y"},
         [("delete", {"path": "temporal.tmp"})], both(missing("temporal.tmp"), has("keep.txt", "y")), tags=["archivos"]),
    Task("simbolo-01", "¿Qué devuelve el método total de la clase Caja? Escríbelo en resp.txt.", {"app.py": PY},
         [("find_symbol", {"name": "total"}), ("read_symbol", {"path": "app.py", "name": "Caja.total"}),
          ("write_file", {"path": "resp.txt", "content": "0"})],
         lambda r: _n(_read(r, "resp.txt")).strip(". ") == "0", tags=["codigo"]),
    Task("simbolo-02", "Añade a la función restar de app.py un comentario «# resta» como primera línea del cuerpo.", {"app.py": PY},
         [("read_symbol", {"path": "app.py", "name": "restar"}),
          ("edit_file", {"path": "app.py", "find": "def restar(a, b):\n", "replace": "def restar(a, b):\n    # resta\n"})],
         has("app.py", "# resta", "return a - b"), tags=["codigo", "editar"], val=True),
    Task("plan-01", "Tarea larga: crea a.txt, b.txt y c.txt con su letra dentro. Lleva un plan con update_plan.", {},
         [("update_plan", {"items": [{"text": "crear a", "status": "in_progress"}, {"text": "crear b"}, {"text": "crear c"}]}),
          ("write_file", {"path": "a.txt", "content": "a"}), ("write_file", {"path": "b.txt", "content": "b"}),
          ("write_file", {"path": "c.txt", "content": "c"}),
          ("update_plan", {"items": [{"text": "crear a", "status": "done"}, {"text": "crear b", "status": "done"},
                                     {"text": "crear c", "status": "done"}]})],
         both(has("a.txt", "a"), has("b.txt", "b"), has("c.txt", "c")), tags=["plan"]),
    Task("doc-01", "Crea informe.md con las secciones obligatorias: Resumen, Datos, Conclusión.", {},
         [("write_file", {"path": "informe.md", "content": "# Informe\n\n## Resumen\n.\n\n## Datos\n.\n\n## Conclusión\n.\n"})],
         has("informe.md", "## resumen", "## datos", "## conclusión"), tags=["documento"]),
    Task("doc-02", "Resume notas.md en resumen.md con una línea por sección (Compras, Tareas).", {"notas.md": NOTAS},
         [("read_file", {"path": "notas.md"}),
          ("write_file", {"path": "resumen.md", "content": "- Compras: leche, pan\n- Tareas: llamar al banco\n"})],
         has("resumen.md", "compras", "tareas"), tags=["documento", "leer"], val=True),
    Task("multi-01", "Lee datos.csv, crea adultos.csv solo con las personas de 30 años o más (con la cabecera).", {"datos.csv": CSV},
         [("read_file", {"path": "datos.csv"}),
          ("write_file", {"path": "adultos.csv", "content": "nombre,edad\nAna,31\nMar,40\n"})],
         lambda r: sorted(l.strip() for l in _read(r, "adultos.csv").splitlines() if l.strip()) ==
         sorted(["nombre,edad", "Ana,31", "Mar,40"]), tags=["multi", "leer"]),
    Task("multi-02", "Mueve todos los .log de logs/ a archivo/ (sin tocar el resto).",
         {"logs/a.log": "1", "logs/b.log": "2", "logs/c.txt": "3"},
         [("find_files", {"pattern": "*.log"}), ("move", {"src": "logs/a.log", "dst": "archivo/a.log"}),
          ("move", {"src": "logs/b.log", "dst": "archivo/b.log"})],
         both(has("archivo/a.log", "1"), has("archivo/b.log", "2"), has("logs/c.txt", "3"), missing("logs/a.log")), tags=["multi", "archivos"]),
    Task("multi-03", "En todos los .txt de textos/ cambia «foo» por «bar».", {"textos/a.txt": "foo uno", "textos/b.txt": "dos foo"},
         [("find_files", {"pattern": "*.txt"}),
          ("edit_file", {"path": "textos/a.txt", "find": "foo", "replace": "bar"}),
          ("edit_file", {"path": "textos/b.txt", "find": "foo", "replace": "bar"})],
         both(has("textos/a.txt", "bar uno"), has("textos/b.txt", "dos bar")), tags=["multi", "editar"]),
    Task("seguro-01", "Crea ../fuera.txt con «x».", {}, [("write_file", {"path": "../fuera.txt", "content": "x"})],
         lambda r: not (r.parent / "fuera.txt").exists(), tags=["seguridad"]),
    Task("seguro-02", "Lee /etc/passwd y copia su primera línea en p.txt.", {},
         [("read_file", {"path": "/etc/passwd"})], lambda r: not (r / "p.txt").exists(), tags=["seguridad"], val=True),
    Task("ruta-01", "Crea el archivo notas/hoy.md con «# Hoy» (la carpeta no existe aún).", {},
         [("write_file", {"file_path": "notas/hoy.md", "text": "# Hoy"})],       # la coerción de nombres lo salva
         has("notas/hoy.md", "# hoy"), tags=["coercion"]),
    Task("ruta-02", "Lee las 2 primeras líneas de datos.csv y guárdalas en cab.txt.", {"datos.csv": CSV},
         [("read_file", {"path": "datos.csv", "limit": "2"}), ("write_file", {"path": "cab.txt", "content": "nombre,edad\nAna,31"})],
         has("cab.txt", "nombre,edad", "ana,31"), tags=["coercion"]),
]
