"""Secciones directas, enlaces antiguos, idiomas y gestión de modelos."""
from _i18n import i18n_text  # VIS-11: textos en frontend/src/i18n/<idioma>.js
from pathlib import Path

FE = Path(__file__).parent.parent / "frontend/src"
SP = (FE / "components/SettingsPanel.jsx").read_text(encoding="utf-8")
ST = (FE / "components/StorageSettings.jsx").read_text(encoding="utf-8")
CSS = (FE / "styles/index.css").read_text(encoding="utf-8")


def test_secciones_directas():
    for key in ("capabilities", "voice"):
        assert f"section()==='{key}'" in SP
        assert f"{key}: [" in SP
    for key, parent in (("sounds","voice"),("alerts","general"),("plan","profile"),("device","general")):
        children = SP.split("const merged = ")[1].split(parent + ":[")[1].split("]")[0]
        assert f"'{key}'" in children
        assert f"section()==='{parent}'" in SP
        assert f'data-merged="{key}"' in SP
    assert "sections.has(id) ? id" in SP


def test_enlaces_antiguos_siguen_llegando_al_sitio_correcto():
    for old, new in (("security", "privacy"), ("abtesting", "experiments"), ("registry", "experiments")):
        assert f"{old}:'{new}'" in SP
    assert "setSection(props.initialSection)" in SP


def test_idiomas_en_desplegable_no_en_botones():
    bloque = SP.split("function AppearanceSettings", 1)[1][:2500]
    assert "<Dropdown" in bloque and "<For each={LANGS}>" not in bloque


def test_borrado_de_modelos_con_confirmacion_y_animacion():
    assert "/api/storage/delete-model" in ST and "confirm: true" in ST
    assert "sto-model" in ST and "removing" in ST
    assert ".sto-model.removing" in CSS and "grid-template-rows: 0fr" in CSS.split(".sto-model.removing", 1)[1][:120]
    assert "prefers-reduced-motion" in CSS.split(".sto-model { display: grid", 1)[1]


def test_textos_nuevos_en_seis_idiomas():
    i18n = i18n_text()
    for k in ("sto.model_delete", "sto.model_confirm", "sto.model_deleted", "sto.model_error"):
        assert i18n.count(f"'{k}':") == 6, k
