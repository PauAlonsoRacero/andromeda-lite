"""F84 — NOTICE y THIRD_PARTY_LICENSES.md; C68 — sin copyleft sin ADR."""
import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _gen():
    spec = importlib.util.spec_from_file_location("gen_third_party", ROOT / "scripts" / "gen_third_party.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_f84_existen_notice_y_licencias_de_terceros():
    assert (ROOT / "NOTICE").read_text(encoding="utf-8").strip()
    assert (ROOT / "THIRD_PARTY_LICENSES.md").read_text(encoding="utf-8").strip()


def test_f84_cada_paquete_del_lock_figura_en_el_archivo():
    texto = (ROOT / "THIRD_PARTY_LICENSES.md").read_text(encoding="utf-8").lower()
    faltan = []
    import importlib.util
    spec = importlib.util.spec_from_file_location("gen_third_party", ROOT / "scripts" / "gen_third_party.py")
    g = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(g)
    for _clave, (n, _v) in g.lock_packages().items():
        if not re.search(rf"\|\s*{re.escape(n.lower())}\s*\|", texto):
            faltan.append(n)
    assert not faltan, f"regenera con scripts/gen_third_party.py: {faltan}"


def test_f84_las_dependencias_npm_de_produccion_figuran():
    texto = (ROOT / "THIRD_PARTY_LICENSES.md").read_text(encoding="utf-8")
    for n in ("solid-js", "marked", "dompurify", "axios"):
        assert re.search(rf"\|\s*{n}\s*\|", texto), n


def test_f84_ollama_y_vera_declarados():
    texto = (ROOT / "THIRD_PARTY_LICENSES.md").read_text(encoding="utf-8")
    assert "Ollama" in texto and "Vera" in texto


def test_c68_el_detector_de_copyleft_detecta_y_el_arbol_actual_esta_limpio():
    m = _gen()
    assert m.COPYLEFT.search("GNU Affero General Public License v3 (AGPL-3.0)") or m.COPYLEFT.search("AGPL-3.0")
    assert m.COPYLEFT.search("GPL-3.0-or-later") and m.COPYLEFT.search("LGPL-2.1")
    assert not m.COPYLEFT.search("MIT") and not m.COPYLEFT.search("Apache-2.0")
    assert "AGPL" not in (ROOT / "THIRD_PARTY_LICENSES.md").read_text(encoding="utf-8").replace("sin AGPL", "")


def test_f84_ci_comprueba_licencias():
    assert "gen_third_party.py --check" in (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
