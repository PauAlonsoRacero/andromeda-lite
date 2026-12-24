"""UX-014 (emojis y radios) y UX-013 (Ajustes con secciones de ≤ 12 controles): los guardianes de scripts/qa en la batería."""
import importlib.util
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]


def _mod(nombre):
    spec = importlib.util.spec_from_file_location(nombre, RAIZ / "scripts" / "qa" / f"{nombre}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_ux014_emojis_no_suben_en_ningun_archivo():
    assert _mod("check_emoji").main(["--check"]) == 0


def test_ux014_check_emoji_detecta_uno_nuevo_y_respeta_la_lista_blanca():
    ce = _mod("check_emoji")
    assert ce.errores({"frontend/src/x.jsx": ["🌐"]}, {}) and not ce.errores({"frontend/src/x.jsx": ["🌐"]}, {"frontend/src/x.jsx": 1})
    assert "✓" in ce.PERMITIDOS and "⚠" not in ce.PERMITIDOS


def test_ux014_radios_con_tokens_y_huerfanos_bajo_techo():
    assert _mod("css_radius_audit").main(["--check"]) == 0
    css = (RAIZ / "frontend/src/styles/index.css").read_text(encoding="utf-8")
    assert "--rad-md: 8px" in css and "--rad-pill: 999px" in css


