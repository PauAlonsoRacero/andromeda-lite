"""1.4 — Interfaz del chat aligerada, «Code» en la barra lateral y voz apagada por defecto. Pruebas de estructura sobre el código fuente;
el comportamiento visible lo recorre tests/e2e/code_flow.py (navegador)."""
import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "frontend/src"
rd = lambda p: (SRC / p).read_text(encoding="utf-8")  # noqa: E731


def test_code_es_una_pestana_de_la_barra_lateral_y_no_un_boton_del_chat():
    # wip-14: Chat y Code se cambian con los iconos junto al título en la barra izquierda (no hay entrada «Code» en la barra lateral)
    assert "id: 'code'" not in rd("components/Sidebar.jsx")
    sb = rd("components/Sidebar.jsx")
    assert "mode-toggle" in sb and "mode.code" in sb and "go('code')" in sb
    app = rd("App.jsx")
    assert "activeTab() === 'code'" in app and "CodeView" in app
    chat = rd("components/Chat.jsx")
    assert "CodePanel" not in chat and "codeView" in chat
    assert "code-seg" not in rd("components/CodePanel.jsx") and "<aside" in rd("components/CodePanel.jsx")


def test_code_sin_carpeta_no_ejecuta_en_el_workspace_por_defecto():
    chat = rd("components/Chat.jsx")
    assert "const code = props.codeView ? { ...codeCfg() } : null" in chat
    assert "if (props.codeView && !code.folderId) { failMessage" in chat


def test_la_barra_del_chat_solo_lleva_lo_esencial():
    chat = rd("components/Chat.jsx")
    footer = chat[chat.index("{/* Footer con botones de acción */}"):chat.index("function ChatActionBtn")]
    # fuera de la barra: biblioteca de prompts, imágenes, crear imagen, mejorar, voz, adjuntos suelto
    for fuera in ("IconBook", "IconImage", "IconPalette", "IconWand", "IconHeadphones", "IconPaperclip"):
        assert fuera not in footer, fuera
    assert chat.count("<ChatActionBtn") <= 2                   # solo «Power/IAs» (y la definición)
    assert '<ItemMenu anchor=' in chat and '<Portal>' in rd("components/ItemMenu.jsx")  # el menú sale a <body>: la tarjeta de cristal recortaría lo que sobresale


def test_voz_apagada_y_descarga_del_modelo_por_defecto():
    st = rd("stores/settings.js")
    assert "persisted('andromeda_voice_mode', false)" in st
    assert "persisted('andromeda_voice_auto_model', true)" in st
    assert "persisted('andromeda_tts_voice', '')" in st
    assert "ensureVoiceModel" in rd("App.jsx")


def test_voz_tiene_su_apartado_con_voz_velocidad_y_prueba():
    vs = rd("components/VoiceSettings.jsx")
    for clave in ("vs.read_on", "vs.voice_pick", "vs.rate", "vs.preview", "vs.auto_model"):
        assert clave in vs, clave
    assert "rankVoices" in vs
