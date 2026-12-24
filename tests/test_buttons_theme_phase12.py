"""Botones liquid glass independientes del tema, transmutación por variables y velos de diálogo (1.4 wip-14)."""
import re
from pathlib import Path

FE = Path(__file__).parent.parent / "frontend/src"
BTN = (FE / "styles/buttons.css").read_text(encoding="utf-8")
LIQ = (FE / "styles/liquid.css").read_text(encoding="utf-8")
IDX = (FE / "styles/index.css").read_text(encoding="utf-8")
IDXJS = (FE / "index.jsx").read_text(encoding="utf-8")


def test_botones_un_solo_sistema_macos_con_el_color_de_acento():
    # wip-15: el color del botón principal ES el acento; no hay colores/formas/brillo de botón aparte
    assert "--ctl-accent: var(--accent-vivid, var(--accent" in BTN
    prim = BTN.split("/* Principal", 1)[1].split("/* Peligro", 1)[0]
    assert "var(--ctl-accent)" in prim and "--btn-" not in BTN
    assert "backdrop-filter" not in BTN.replace("Sin backdrop-filter", "")        # viven dentro de diálogos que ya difuminan
    assert ".btn:active" in BTN and ".btn:focus-visible" in BTN                  # siempre con estado pulsado y foco visible
    assert ".btn-danger" in BTN and "--ctl-danger" in BTN.split("/* Peligro", 1)[1]    # destructivo = texto rojo, nunca el principal
    for css in (IDX, LIQ):
        assert not re.search(r"^\.btn(-primary|-danger|-glass)?\s*\{", css, re.M), "botones solo en buttons.css"


def test_buttons_css_se_carga_el_ultimo_y_sin_overrides_por_diseno():
    assert IDXJS.index("buttons.css") > IDXJS.index("settings-mac.css") > IDXJS.index("liquid.css")
    for css in (IDX, LIQ):
        assert not re.search(r"body\.design-11[^{]*\.btn(-primary)?\s*\{", css)


def test_la_x_de_ajustes_no_se_toca_y_mantiene_su_posicion_absoluta():
    assert "cfg-close" not in BTN


def test_ya_no_hay_personalizacion_de_botones_solo_acento():
    sp = (FE / "components/SettingsPanel.jsx").read_text(encoding="utf-8")
    for k in ("btn.color", "btn.shape", "btn.gloss", "applyButtonStyle", "buttonstyle"):
        assert k not in sp
    app = (FE / "App.jsx").read_text(encoding="utf-8")
    assert "applyButtonStyle" not in app and "buttonstyle" not in app
    assert not (FE / "services/buttonstyle.js").exists()
    st = (FE / "stores/settings.js").read_text(encoding="utf-8")
    assert "btnColor" not in st and "btnGloss" not in st and "btnShape" not in st
    # los acentos son los colores de sistema de macOS (sobrios, sin degradados)
    for hexa in ("#0a7cff", "#a550a7", "#f74f9e", "#ff5257", "#f7821b", "#ffc600", "#62ba46"):
        assert hexa in st.lower()


def test_transmutacion_mezcla_variables_registradas_y_no_todo_el_dom():
    assert "@property --bg-0" in LIQ and "@property --orb-1" in LIQ and "<number>#" in LIQ
    bloque = LIQ.split("html.transmuting, html.transmuting body {", 1)[1].split("}", 1)[0]
    assert "--glass" in bloque and "--text-1" in bloque
    assert "html.transmuting body *" not in LIQ                               # el selector universal con !important ya no existe
    assert "transition: none !important" in LIQ                               # reduce motion: cambio instantáneo


def test_velos_con_blur_en_pseudo_elemento_para_que_el_dialogo_difumine_la_app():
    for ov in (".settings-overlay", ".sys-overlay", ".cfg-overlay", ".pal-overlay"):
        assert f"{ov}::before" in LIQ
    assert re.search(r"\.settings-overlay, \.sys-overlay, \.cfg-overlay, \.pal-overlay \{ background: none; backdrop-filter: none;", LIQ)


def test_no_se_declara_webkit_backdrop_filter_a_mano():
    for p in (FE / "styles").glob("*.css"):
        assert "-webkit-backdrop-filter" not in p.read_text(encoding="utf-8"), p.name
