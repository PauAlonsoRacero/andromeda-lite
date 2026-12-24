"""DOC-04: docs/arquitectura/README.md. Cada mitigación de la tabla de superficies enlaza al menos una prueba que existe (o dice
que no la hay), todos los enlaces relativos del documento resuelven y el diagrama de procesos está presente."""
import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
DOC = RAIZ / "docs" / "arquitectura" / "README.md"
LINK = re.compile(r"\]\(([^)\s]+)\)")


def _tabla_superficies() -> list[list[str]]:
    texto = DOC.read_text(encoding="utf-8")
    seccion = texto.split("## 2.", 1)[1].split("\n## ", 1)[0]
    filas = [ln for ln in seccion.splitlines() if ln.startswith("|") and not ln.startswith("|---")]
    return [[c.strip() for c in ln.strip("|").split("|")] for ln in filas[1:]]


def test_doc04_cada_mitigacion_enlaza_una_prueba_que_existe():
    filas = _tabla_superficies()
    assert len(filas) >= 8
    for f in filas:
        prueba = f[3]
        enlaces = [l for l in LINK.findall(prueba) if "tests/" in l]
        if not enlaces:
            assert re.search(r"sin prueba|no hay prueba|manual", prueba, re.I), f"{f[0]}: sin enlace a prueba ni aviso"
            continue
        for l in enlaces:
            assert (DOC.parent / l.split("#")[0]).resolve().is_file(), f"{f[0]}: {l} no existe"


def test_doc04_enlaces_relativos_resuelven():
    rotos = []
    for l in LINK.findall(DOC.read_text(encoding="utf-8")):
        if re.match(r"[a-z]+:", l) or l.startswith("#"):
            continue
        if not (DOC.parent / l.split("#")[0]).resolve().exists():
            rotos.append(l)
    assert not rotos, rotos


def test_doc04_diagrama_de_procesos_y_columna_de_limites():
    texto = DOC.read_text(encoding="utf-8")
    assert "```mermaid" in texto and "127.0.0.1" in texto
    assert all(len(f) >= 5 for f in _tabla_superficies())          # la columna «No probado / límite» no desaparece
