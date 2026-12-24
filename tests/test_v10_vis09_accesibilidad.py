"""VIS-09 — accesibilidad: trampa de foco común, contraste del teal claro, etiquetas y transparencia reducida en todos los
diseños. La comprobación con axe en 1.0/1.1/1.2 × oscuro/claro y la trampa de foco real están en tests/e2e/axe_flow.py
(tests/test_e2e_axe.py, marcada lenta)."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "frontend/src"


def _lum(h):
    c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def _ratio(a, b):
    la, lb = sorted([_lum(a), _lum(b)], reverse=True)
    return (la + 0.05) / (lb + 0.05)


def test_teal_del_tema_claro_cumple_45():
    css = (SRC / "styles/index.css").read_text(encoding="utf-8")
    assert "--teal:   #6363c6;" in css
    assert _ratio("#6363c6", "#ffffff") >= 4.5 and _ratio("#6363c6", "#f4f6fb") >= 4.5


def test_trampa_de_foco_instalada_y_la_paleta_conserva_su_tab():
    app = (SRC / "App.jsx").read_text(encoding="utf-8")
    assert "installFocusTrap(document)" in app
    assert "data-own-tab" in (SRC / "components/CommandPalette.jsx").read_text(encoding="utf-8")
    ft = (SRC / "services/focustrap.js").read_text(encoding="utf-8")
    assert "outline" not in ft                                      # no toca el indicador de foco


def test_deslizadores_con_nombre_accesible():
    sp = (SRC / "components/SettingsPanel.jsx").read_text(encoding="utf-8")
    for v in ("orbSpeed", "orbIntensity"):   # UI2: el tamaño de los focos se fue con los fondos antiguos
        linea = next(x for x in sp.splitlines() if f"value={{S.{v}()}}" in x and 'type="range"' in x)
        assert "aria-label=" in linea, v


def test_transparencia_reducida_en_todos_los_disenos():
    css = (SRC / "styles/ui12.css").read_text(encoding="utf-8")
    bloque = css[css.index("VIS-09: transparencia reducida"):]
    assert "@media (prefers-reduced-transparency: reduce)" in bloque and "body.design-11" not in bloque.split("}")[0]


def test_axe_recorre_los_tres_disenos_y_ambos_temas():
    flow = (ROOT / "tests/e2e/axe_flow.py").read_text(encoding="utf-8")
    assert 'for d in ("1.0", "1.1", "1.2"):' in flow and 'for tema in ("dark", "light"):' in flow and "zz-modal" in flow
