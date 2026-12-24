"""F78 — el catalán se acepta en el backend y en las piezas que dependen del idioma."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_idioma_ca_aceptado_y_directiva_en_catala(monkeypatch, tmp_path):
    from tests.test_desktop_path import _client
    c = _client(tmp_path, monkeypatch)
    r = c.post("/api/settings/language", json={"language": "ca"})
    assert r.status_code == 200, r.text
    from app.specialists import identity
    monkeypatch.setenv("ANDROMEDA_LANGUAGE", "ca")
    assert "català" in identity._language_directive()


def test_pieces_dependents_de_l_idioma_tenen_ca():
    from app.core import linear_orchestrator, vision
    assert "ca" in linear_orchestrator._FRASES and "ca" in vision._INSTRUCCION
    assert set(linear_orchestrator._FRASES["ca"]) == set(linear_orchestrator._FRASES["fr"])


def test_splash_de_escritorio_traducido_a_catalan():
    src = (ROOT / "desktop.py").read_text(encoding="utf-8")
    bloque = src[src.index("_SPLASH_I18N = {"):src.index("_LANG = _detect_lang()")]
    claves = re.findall(r'^    "(\w+)":\s*\{', bloque, re.M)
    assert len(claves) >= 7   # BOOT-03 añade claves del splash y del error de 1.2
    assert bloque.count('"ca":') == len(claves)
