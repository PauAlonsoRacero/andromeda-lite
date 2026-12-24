"""Chats de Code con historial propio y conversión chat ↔ Code (la lógica pura la prueba frontend/test/convKind.test.mjs;
el recorrido real con navegador, tests/e2e/code_flow.py)."""
from _i18n import i18n_text  # VIS-11: textos en frontend/src/i18n/<idioma>.js
import re
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "frontend/src"
KEYS = ["convert", "title_to_code", "title_to_chat", "go_code", "go_chat", "cancel", "folder", "no_folders", "c_to_code_history",
        "c_to_code_agent", "c_to_code_folder", "c_to_code_project", "c_to_chat_history", "c_to_chat_agent", "c_to_chat_undo",
        "c_keeps_messages", "move_code", "move_chat"]


def _read(p):
    return (SRC / p).read_text(encoding="utf-8")


def test_las_seis_lenguas_tienen_todas_las_claves_de_conversion():
    s = i18n_text()
    partes = re.split(r"(?m)^(?=.*'conv\.convert':)", s)
    assert len(partes) == 7
    for lang, parte in zip(["es", "en", "de", "zh", "fr", "ca"], partes[1:], strict=True):
        bloque = parte.split("\n  },")[0]
        faltan = [k for k in KEYS if f"'conv.{k}'" not in bloque]
        assert not faltan, (lang, faltan)


def test_cada_historial_filtra_por_tipo_y_la_pestana_decide_el_tipo_nuevo():
    assert "filterByKind(conversations(), histKind())" in _read("components/Sidebar.jsx")
    assert "filterByKind(conversations(), 'chat')" in _read("components/ChatsListPanel.jsx")
    app = _read("App.jsx")
    assert "setDefaultKind(want" in app and "activateKind(want)" in app and "if (chatState.isStreaming) return" not in app, "cambiar de pestaña no debe cortar una respuesta en curso"
    chat = _read("stores/chat.js")
    assert "kindOf(c) === kind" in chat, "no se reutiliza una conversación vacía de otro tipo"


def test_la_configuracion_de_code_es_de_cada_chat_y_no_se_pisa_al_cambiar():
    cv = _read("components/CodeView.jsx")
    assert "applied !== id" in cv and "setConvCode(id, cfg)" in cv and "defer: true" in cv


def test_el_dialogo_fija_el_destino_antes_de_convertir():
    """`to()` depende del tipo actual: tras convertir se invierte, y navegaba a la pestaña equivocada."""
    d = _read("components/ConvertDialog.jsx")
    assert "const target = to()" in d and "props.go?.(target)" in d


def test_la_carpeta_y_el_perfil_son_desplegables_reactivos_en_la_barra_de_code():
    """Antes eran <select> que había que reaplicar a mano cuando llegaban las opciones; ahora son Dropdown con `value` reactivo
    (se recalcula solo) y el panel derecho es solo de revisión."""
    cv = _read("components/CodeComposerBar.jsx")              # Code como Claude Code: la carpeta y el perfil van en la fila del compositor
    assert "<Dropdown" in cv and "value={" in cv
    assert "<select" not in _read("components/CodePanel.jsx")
