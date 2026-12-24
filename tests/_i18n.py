"""VIS-11: los textos viven en frontend/src/i18n/<idioma>.js. Para las pruebas que buscan claves o recorren los bloques
por idioma, `i18n_text()` devuelve el mismo formato que tenía el antiguo stores/i18n.js (cabecera + `const DICT = {`
con un bloque `  es: {` … `  },` por idioma), sin depender de dónde viva cada archivo."""
from __future__ import annotations

from pathlib import Path

FRONT = Path(__file__).resolve().parents[1] / "frontend" / "src"
LANGS = ("es", "en", "de", "zh", "fr", "ca")


def locale_body(lang: str) -> str:
    s = (FRONT / "i18n" / f"{lang}.js").read_text(encoding="utf-8")
    ini = s.index("export default {\n") + len("export default {\n")
    fin = s.rindex("}")
    return s[ini:fin]


def i18n_text() -> str:
    cab = (FRONT / "stores" / "i18n.js").read_text(encoding="utf-8")
    bloques = "".join(f"  {l}: {{\n{locale_body(l)}  }},\n" for l in LANGS)
    return cab + "\nconst DICT = {\n" + bloques + "}\n"
