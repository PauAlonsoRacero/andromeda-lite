"""Fase D2 — F67 (fuentes) y F68 (marked 18, eslint 10)."""
import json
import re
from pathlib import Path

FE = Path(__file__).resolve().parents[1] / "frontend"
PKG = json.loads((FE / "package.json").read_text(encoding="utf-8"))


def test_f67_solo_subconjuntos_latinos_en_woff2():
    css = (FE / "src" / "fonts.css").read_text(encoding="utf-8")
    assert "woff2" in css and not re.search(r"format\('woff'\)|\.woff\)", css)
    subsets = set(re.findall(r"/\* [\w-]+?-(latin(?:-ext)?)-\d+-normal \*/", css))
    assert subsets == {"latin", "latin-ext"}
    for ajeno in ("cyrillic", "greek", "vietnamese"):
        assert ajeno not in css


def test_f67_index_no_importa_fontsource_completo():
    idx = (FE / "src" / "index.jsx").read_text(encoding="utf-8")
    assert "fonts.css" in idx and "@fontsource" not in idx
    # el token de sesión sigue siendo lo primero que se importa
    assert idx.index("services/session.js") < idx.index("fonts.css")


def test_f67_el_script_generador_existe():
    assert (FE / "scripts" / "gen-fonts.mjs").exists()


def test_f68_marked_18_y_eslint_10_sin_opciones_eliminadas():
    assert PKG["dependencies"]["marked"].lstrip("^~").startswith("18")
    assert PKG["devDependencies"]["eslint"].lstrip("^~").startswith("10")
    md = (FE / "src" / "services" / "markdown.js").read_text(encoding="utf-8")
    assert "headerIds" not in md and "mangle" not in md
    assert md.count("sanitize") >= 1 and "DOMPurify" in md
