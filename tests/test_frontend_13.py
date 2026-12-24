"""1.3 — capa de movimiento/cristal, sonidos e historial agrupado (comprobaciones estáticas)."""
import re
from pathlib import Path

FE = Path(__file__).resolve().parent.parent / "frontend/src"


def _read(p):
    return (FE / p).read_text(encoding="utf-8")


def test_liquid_css_loaded_after_index_css():
    idx = _read("index.jsx")
    assert idx.index("styles/index.css") < idx.index("styles/liquid.css")
    assert "initGlassLight" in idx


def test_liquid_css_respects_reduced_motion_and_no_anim():
    css = _read("styles/liquid.css")
    assert "prefers-reduced-motion: reduce" in css
    assert "body.no-anim" in _read("styles/index.css")   # el modo sin animaciones vive en index.css
    assert "no-anim" in _read("components/FieldBg.jsx") and ":not(.no-anim)" in _read("styles/andromeda2.css")   # UI2: fondo y entrada


def test_liquid_css_has_wide_gamut_only_behind_supports():
    css = _read("styles/liquid.css")
    for m in re.finditer(r"display-p3", css):
        before = css[:m.start()]
        assert "@supports" in before, "color P3 fuera de @supports"
    assert "(color-gamut: p3)" in css


def test_all_shared_keyframes_redefined():
    css = _read("styles/liquid.css")
    for k in ("fadeUp", "springIn", "modalPop", "modalPopOut", "pageEnter", "palIn", "spIn"):
        assert re.search(rf"@keyframes {k}\b", css), k


def test_sounds_wired_to_window_buttons_and_chat():
    # SND-04 (mapa B.3): cerrar suena; minimizar/maximizar son «Nunca»
    tb = _read("components/TitleBar.jsx")
    assert "SOUND_OF = { close: 'close' }" in tb
    assert "playSound('send')" in _read("stores/chat.js")
    assert "playSound('ready')" in _read("App.jsx")


def test_sound_settings_persist_and_have_ui():
    st = _read("stores/settings.js")
    assert "andromeda_sound_on" in st and "andromeda_sound_volume" in st
    assert "andromeda_sound_level" in st and "andromeda_sound_background" in st   # SND-05 (el paquete de síntesis ya no se usa)
    # El volumen vive solo en Configuración, nunca en la pantalla principal
    assert "Sound" not in _read("components/TopBar.jsx")
    assert not (Path(__file__).parent.parent / "frontend/src/components/SoundControl.jsx").exists()
    panel = _read("components/SettingsPanel.jsx")
    assert 'data-merged="sounds"' in panel and "<SoundSettings" in panel   # 1.4 wip-15: «Sonido» es una subsección de General
    ss = _read("components/SoundSettings.jsx")
    assert "setSoundVolume" in ss and "setSoundOn" in ss and "setSoundLevel" in ss and "setSoundBackground" in ss


def test_new_sound_events_are_wired():
    assert "playSound('copy')" in _read("components/MessageBubble.jsx")
    chat = _read("stores/chat.js")
    assert "playSound('delete')" in chat and "playSound('new_item')" in chat
    app = _read("App.jsx")
    assert "playSound('panel_open')" in app and "playSound('palette')" in app and "playSound('switchTab')" not in app   # B.3: cambiar de página «Nunca»
    assert "playSound('record_start')" in _read("components/Chat.jsx")


def test_topbar_stacks_above_main_for_popovers():
    """Regresión: el desplegable del altavoz quedaba bajo <main> (el contenedor
    animado crea su propio contexto de apilamiento)."""
    app = _read("App.jsx")
    assert re.search(r'enter-stagger enter-2"[^>]*z-index:\s*40', app)


def test_permissions_policy_allows_mic_for_self_only():
    """Regresión: el dictado no podía usar el micrófono (Permissions-Policy: microphone=())."""
    # v10 (SEC-06): se comprueba el comportamiento, no el texto del archivo (las cabeceras tienen ahora una sola definición).
    from starlette.responses import Response
    from app.middleware_security import apply_security_headers
    app_, vista = Response(), Response()
    apply_security_headers(app_, "/api/chat")
    apply_security_headers(vista, "/api/files/view/x")
    assert app_.headers["Permissions-Policy"] == "camera=(), microphone=(self), geolocation=()"
    assert vista.headers["Permissions-Policy"] == "camera=(), microphone=(), geolocation=()"


def test_auth_store_keeps_local_session_token_for_axios():
    """Regresión: auth.js borraba X-Andromeda-Token de axios al arrancar sin cuenta → 403 en todo POST."""
    a = _read("stores/auth.js")
    # el token local sigue llegando a toda llamada local, ahora por interceptor (session.js, N41-001) y no por axios.defaults
    assert "import '../services/session.js'" in a
    ses = _read("services/session.js")
    assert "interceptorAxios(sessionToken, origin)" in ses and "axios.interceptors.request.use(add)" in ses
    # la cuenta, aparte, en Authorization: Bearer, solo al origen local y sin cabeceras globales
    assert "interceptorBearer" in a and "`Bearer ${tok}`" in a
    assert "axios.defaults.headers.common['Authorization'] =" not in a
    assert "axios.defaults.headers.common['X-Andromeda-Token'] =" not in a
    assert "common['X-Andromeda-Token'] = s.token" not in a
    sse = _read("services/sse.js")
    assert "headers['X-Andromeda-Token'] = saved.token" not in sse and "Bearer ${saved.token}" in sse
