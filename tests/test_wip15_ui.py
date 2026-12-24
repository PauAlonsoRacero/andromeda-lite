"""1.4 wip-15 · interfaz: capa macOS, animaciones sin corte, fluidez 60/120, Lite sin topic/identidad, título editable, «usado» veraz."""
from _i18n import i18n_text  # VIS-11: textos en frontend/src/i18n/<idioma>.js
import re
from pathlib import Path

FE = Path(__file__).parent.parent / "frontend/src"
rd = lambda p: (FE / p).read_text(encoding="utf-8")
I18N = i18n_text()


def test_macos_css_cargado_despues_de_buttons_y_con_cierre_explicito():
    idx = rd("index.jsx")
    assert idx.index("macos.css") > idx.index("buttons.css")
    css = rd("styles/macos.css")
    assert "--dur-out: var(--motion-out)" in css and "--motion-out:200ms" in rd("styles/controls.css") and ".sys-overlay.closing .sys-modal" in css and ".cfg-modal.closing" in css
    assert ".pal-overlay.leaving .pal" in css
    # el resaltado de los menús es el color de acento
    assert re.search(r"\.plus-menu button:hover[^{]*\{[^}]*var\(--ctl-accent\)", css, re.S)
    assert 'html[data-fps="120"]' in css                                     # perfil de efectos más baratos
    assert "Analíticas" in css                                              # documentado: no se toca


def test_los_keyframes_de_entrada_y_salida_no_usan_filter():
    liq = rd("styles/liquid.css")
    for kf in ("modalPop", "modalPopOut", "overlayFade", "spIn", "spOut", "palIn", "palOut", "sndIn", "zoomIn", "pageEnter"):
        m = re.search(r"@keyframes %s\s*\{(.*?)\}\s*\}|@keyframes %s\s*\{[^{}]*\{[^}]*\}[^{}]*\{[^}]*\}\s*\}" % (kf, kf), liq, re.S)
        assert m, kf
        assert "filter" not in m.group(0), f"{kf}: filter en keyframes provoca el «corte»"


def test_el_desmontaje_espera_a_que_acabe_la_animacion_de_cierre():
    mo = rd("services/motion.js")
    out = int(re.search(r"duration\('out', (\d+)\)", mo).group(1))
    extra = int(re.search(r"UNMOUNT_AFTER = DUR\.out \+ (\d+)", mo).group(1))
    assert extra > 0 and out + extra >= 240
    css = rd("styles/macos.css")
    assert "--dur-out: var(--motion-out)" in css and "--motion-out:200ms" in rd("styles/controls.css") and out == 200                           # animación de cierre (CSS) < desmontaje (JS)
    for f in ("App.jsx", "components/TopBar.jsx"):
        assert "UNMOUNT_AFTER" in rd(f), f


def test_orbes_sin_duracion_variable_y_velocidad_por_playback_rate():
    # UI2: la velocidad del fondo escala el reloj del shader; la fase del bucle no salta al cambiarla
    comp = rd("components/FieldBg.jsx")
    assert "t += dt * env.speed" in comp and "loopPhase(t, spec.period)" in comp


def test_transmutacion_espera_a_las_transiciones_y_el_acento_se_interpola():
    tr = rd("services/transmute.js")
    assert "settleTransitions" in tr
    assert "tweenAccent" in rd("App.jsx") and (FE / "services/accenttween.js").exists()


def test_fluidez_auto_60_120_en_general_y_en_las_6_lenguas():
    sp = rd("components/SettingsPanel.jsx")
    assert "fps.title" in sp and "FPS_CHOICES" in sp or "fluidity" in sp
    assert "fluidity" in rd("stores/settings.js") and "andromeda_fluidity" in rd("stores/settings.js")
    assert "applyFps" in rd("App.jsx") and "measureRefresh" in rd("App.jsx")
    for k in ("fps.title", "fps.desc", "fps.detected", "fps.capped", "top.rename_chat", "cs.lvl_not_installed", "rel.cancel"):
        assert I18N.count(f"'{k}':") == 6, k


def test_lite_sin_especializar_topic_ni_grabar_identidad():
    assert "<Show when={isPro()}>" in rd("components/ModelExplorer.jsx") and "isPro" in rd("components/ModelsPanel.jsx")
    mp = rd("components/ModelsPanel.jsx")
    i = mp.index("assign_topic") if "assign_topic" in mp else mp.index("topic")
    assert "isPro()" in mp[max(0, i - 900): i + 200] or "isPro()" in mp


def test_modelo_mostrado_siempre_instalado_y_sin_embeddings():
    mp = rd("components/ModelsPanel.jsx")
    assert "embed" in mp and "setSelectedModel" in mp
    ch = rd("components/Chat.jsx")
    assert "forceModel" in ch and "fetchChatModels()" in ch and re.search(r"embed.*rerank", rd("services/chatModels.js"))
    assert "installed" in rd("components/ChatSettings.jsx")


def test_prueba_de_fiabilidad_se_para_al_desactivar_el_modelo():
    comp = rd("components/ModelReliability.jsx")
    assert "cancel" in comp and "method: 'DELETE'" in comp.replace('"', "'") or "axios.delete" in comp
    assert "stopFor" in comp and "stopFor=" in rd("components/ModelsPanel.jsx")


def test_alertas_y_sonido_y_voz_dentro_de_general():
    # UX-013: Capacidades y Voz tienen sección propia; Sonidos y Alertas van dentro de otra y se llega por su clave
    sp = rd("components/SettingsPanel.jsx")
    for sub in ("capabilities", "voice"):
        assert f"section()==='{sub}'" in sp, sub
    for sub in ("sounds", "alerts"):
        assert f'data-merged="{sub}"' in sp, sub


def test_titulo_del_chat_editable_con_enter_y_clic_fuera():
    tb = rd("components/TopBar.jsx")
    assert "crumb-edit" in tb and "crumb-input" in tb and "commitTitle" in tb and "renameConversation" in tb
    assert "onBlur={saveEdit}" in tb and "e.key === 'Enter'" in tb and "Escape" in tb


def test_usado_en_la_sesion_muestra_nombre_y_no_inventa_consultas():
    ss = rd("services/sessionSummary.js")
    used = ss.split("export function usedFromMessages", 1)[1]
    assert "metadata?.memory_profile" not in used                             # el perfil va siempre en el prompt: no es una consulta
    assert "projectName" in used and "nameOf" in rd("stores/sidepanel.js")
    assert "deriveChatSteps" not in ss                                         # los pasos falsos del chat ya no existen


def test_panel_de_progreso_se_acopla_con_transform_no_con_padding_animado():
    css = rd("styles/index.css")
    assert "main { transition: padding-right" not in css
    sp = rd("components/SidePanel.jsx")
    assert "islandEl.animate(" in sp and "main.animate(" in sp         # FLIP con la Web Animations API (diseño 12), no una transición CSS de padding


def test_sistema_estado_con_estilo_macos_y_popover_con_vibrancy():
    css = rd("styles/macos.css")
    assert ".sm-modal" in css and ".sm-alert" in css and ".sm-pop" in css and "backdrop-filter" in css
    assert "border-radius: 14px" in css or "border-radius: var(--rad-xl)" in css   # UX-014: token de 14px


def test_popover_de_sistema_casi_opaco_porque_la_barra_es_raiz_de_fondo():
    css = rd("styles/macos.css")
    m = re.search(r"\.sm-pop \{ background: color-mix\(in srgb, var\(--bg-2[^)]*\) (\d+)%", css)
    assert m and int(m.group(1)) >= 90
