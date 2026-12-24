"""Panel de Progreso: botón de fijar, ancho cerrado medido en un clon invisible y miniaturas de salidas."""
from _i18n import i18n_text  # VIS-11: textos en frontend/src/i18n/<idioma>.js
from pathlib import Path

FE = Path(__file__).parent.parent / "frontend/src"
SP = (FE / "components/SidePanel.jsx").read_text(encoding="utf-8")
CSS = (FE / "styles/index.css").read_text(encoding="utf-8")
APP = (FE / "App.jsx").read_text(encoding="utf-8")


def test_boton_fijar_con_estado_accesible_y_persistencia():
    assert "sp-pin" in SP and "aria-pressed={sidePanelPinned()}" in SP
    store = (FE / "stores/sidepanel.js").read_text(encoding="utf-8")
    assert "andromeda_sp_pinned" in store and "try" in store           # persistido, tolerante a localStorage bloqueado


def test_animacion_flip_y_main_cede_el_ancho():
    assert "islandEl.animate(" in SP and "cubic-bezier(.4, 0, .15, 1)" in SP
    assert "sp-docked" in APP and "main.sp-docked" in CSS and "padding-right" in CSS


def test_ancho_cerrado_se_mide_en_un_clon_invisible():
    assert "sp-measure" in SP and "measEl" in SP
    assert "headEl" not in SP                                          # ya no se mide el botón real (quedaba desfasado al cerrar)
    assert "visibility: hidden" in CSS.split(".sp-trigger.sp-measure", 1)[1].split("}", 1)[0]


def test_salidas_en_miniaturas_y_usado_con_todas_las_familias():
    assert "sp-thumbs" in SP and "msgOutputs" in SP
    for kind in ("uploads", "web", "memory", "project"):
        assert f"{kind}:" in SP


def test_claves_i18n_nuevas_en_los_seis_idiomas():
    i18n = i18n_text()
    for k in ("side.pin", "side.unpin", "side.project", "side.mem_profile"):
        assert i18n.count(f"'{k}':") == 6, k
