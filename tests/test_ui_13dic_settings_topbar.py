"""13-dic: Configuración LLM de Lite, una sola luz de estado, aviso de micrófono efímero, botón de enviar y Canvas."""
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "frontend" / "src"


def rd(rel: str) -> str:
    return (SRC / rel).read_text(encoding="utf-8")


def test_popover_del_equipo_tiene_una_sola_luz():
    ind = rd("components/SysIndicator.jsx")
    assert "sm-pop-sub" not in ind and "stateText()}" not in ind.split("sm-pop-head")[1].split("sm-pop-bars")[0]
    assert "<ModelStatus" in ind


def test_lite_niveles_sin_restos_de_pro():
    mp = rd("components/ModelsPanel.jsx")
    assert "<LiteLlmSettings />" in mp and "view() === 'specialists' && !isPro()" in mp
    lite = rd("components/LiteLlmSettings.jsx")
    for prohibido in ("SetupWizard", "FootprintCard", "ollama_connected", "your_ai", "RoutingExplain", "generalist_label"):
        assert prohibido not in lite
    assert "/api/power/levels/" in lite and "PowerPack" in lite and "/api/system/info" in lite
    sp = rd("components/SettingsPanel.jsx")
    assert "<Show when={isPro()}><RoutingExplain /></Show>" in sp
    assert "<DeviceSettings />" in sp


def test_huella_minima_en_general():
    dev = rd("components/DeviceSettings.jsx")
    assert "/api/power/footprint" in dev and "fp.title" in dev


def test_aviso_de_voz_se_va_solo_y_al_cambiar_de_chat():
    chat = rd("components/Chat.jsx")
    assert "voiceErrTimer = setTimeout" in chat and "6000" in chat
    assert "activeConvId(); untrack(() => setVoiceErr(''))" in chat
    assert "onCleanup(() => { clearTimeout(voiceErrTimer); setVoiceErr('') })" in chat


def test_boton_enviar_mac():
    chat = rd("components/Chat.jsx")
    assert 'class="send-mac"' in chat and "data-send-btn" in chat
    assert ".send-mac.stop .send-mac-stop" in rd("styles/ui12.css")


def test_canvas_tiene_pagina_alinear_y_estilos():
    dz = rd("artifacts/design/DesignEnv.jsx")
    for k in ("alignTo", "TEXT_PRESETS", "SWATCHES", "opBackground(p.b, c)", "dz.align_page"):
        assert k in dz


def test_configuracion_anima_secciones():
    assert "cfg-enter" in rd("components/SettingsPanel.jsx")
    css = rd("styles/settings-27.css")
    assert "prefers-reduced-motion" in css and "@keyframes cfg-in" in css
    assert "./styles/settings-27.css" in rd("index.jsx")
