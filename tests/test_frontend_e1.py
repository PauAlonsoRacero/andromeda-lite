"""E1 — panel lateral derecho (botón de archivo en la barra superior)."""
from _i18n import i18n_text  # VIS-11: textos en frontend/src/i18n/<idioma>.js
import re
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "frontend/src"
CLAVES = ["open", "title", "close", "step", "progress", "outputs", "used", "no_plan", "no_outputs", "no_used",
          "uploads", "docs", "memory", "web", "skill", "file", "op_create", "op_modify", "op_delete", "op_move",
          "undo", "undone", "undo_conflict", "undo_error"]


def test_boton_del_panel_va_bajo_sistema_con_nombre_accesible():
    """El disparador vive en SidePanel (flotante bajo «Sistema»), no en la barra superior."""
    sp = (SRC / "components/SidePanel.jsx").read_text(encoding="utf-8")
    assert "sp-trigger" in sp and "aria-label={t('side.open')}" in sp and "aria-expanded" in sp
    assert "toggleSidePanel" not in (SRC / "components/TopBar.jsx").read_text(encoding="utf-8")
    css = (SRC / "styles/index.css").read_text(encoding="utf-8")
    # Va DENTRO de <main> (absolute): una posición fija en px chocaba con «Sistema» en macOS, donde la barra de título mide otra cosa.
    assert re.search(r"\.sp-island \{ position: absolute; top: 10px", css)
    assert ".sp-card" not in css and "sp-card" not in sp, "no debe abrirse un cuadrado aparte: el botón mismo se ensancha"
    app = (SRC / "App.jsx").read_text(encoding="utf-8")
    assert app.index("<SidePanel") > app.index("<main") and app.index("<SidePanel") < app.index("</main>")


def test_el_panel_tiene_animacion_de_entrada_y_de_salida_desde_el_boton():
    css = (SRC / "styles/index.css").read_text(encoding="utf-8")
    """El botón se convierte en el panel: ancho, radio y alto (grid 0fr→1fr) transicionan sobre el MISMO elemento."""
    assert re.search(r"\.sp-island \{[^}]*transition: width", css) and "grid-template-rows: 0fr" in css and "grid-template-rows: 1fr" in css
    assert re.search(r"\.sp-island\.open \{[^}]*border-radius", css) and "@keyframes spPulse" in css
    sp = (SRC / "components/SidePanel.jsx").read_text(encoding="utf-8")
    assert "<Show when={mounted()}" not in sp and "inert=" in sp


def test_boton_de_actualizacion_solo_con_version_nueva_y_encima_de_la_build():
    s = (SRC / "components/Sidebar.jsx").read_text(encoding="utf-8")
    i_btn, i_build = s.index('class="up-btn"'), s.index('title={`Build ${APP_BUILD}`}')
    assert i_btn < i_build, "el botón debe ir encima de la línea de build"
    assert "<Show when={update()}>" in s[:i_btn][-200:]
    assert s.count('title={`Build ${APP_BUILD}`}') == 1
    assert "Andromeda {APP_VERSION_LABEL}" in s[i_build:]
    assert "</Show>" in s[i_btn:i_build]


def test_app_monta_el_panel_a_nivel_raiz():
    s = (SRC / "App.jsx").read_text(encoding="utf-8")
    assert "components/SidePanel.jsx" in s and "<SidePanel" in s


def test_las_cinco_lenguas_tienen_todas_las_claves_del_panel():
    s = i18n_text()
    for n, lang in enumerate(["es", "en", "de", "zh", "fr"]):
        ini = s.index(f"\n  {lang}: {{")
        fin = s.index("\n  },", ini) if n < 4 else len(s)
        bloque = s[ini:fin]
        faltan = [k for k in CLAVES if f"'side.{k}'" not in bloque]
        assert not faltan, f"{lang}: faltan {faltan}"


def test_el_panel_respeta_reduced_motion_y_cierra_con_escape():
    css = (SRC / "styles/index.css").read_text(encoding="utf-8")
    assert re.search(r"prefers-reduced-motion[^}]*\{[^}]*\.sp-island", css, re.S)
    assert "Escape" in (SRC / "components/SidePanel.jsx").read_text(encoding="utf-8")


def _bloque(s, lang):
    langs = ["es", "en", "de", "zh", "fr"]
    n = langs.index(lang)
    ini = s.index(f"\n  {lang}: {{")
    return s[ini:s.index("\n  },", ini) if n < 4 else len(s)]


def test_e2_dialogos_de_copia_y_actualizacion_estan_conectados():
    sp = (SRC / "components/SettingsPanel.jsx").read_text(encoding="utf-8")
    assert "BackupDialog" in sp and "conv-import" not in sp, "el selector antiguo sin vista previa sigue activo"
    assert "UpdateDialog" in (SRC / "components/Sidebar.jsx").read_text(encoding="utf-8")
    bd = (SRC / "components/BackupDialog.jsx").read_text(encoding="utf-8")
    assert "/api/backup/inspect" in bd and "/api/backup/restore" in bd
    assert "innerHTML={renderMarkdown(" in (SRC / "components/UpdateDialog.jsx").read_text(encoding="utf-8")


def test_e2_claves_i18n_en_las_cinco_lenguas():
    s = i18n_text()
    claves = [f"bk.{k}" for k in ("title", "intro", "choose", "conversations", "memories", "files", "merge_note", "restore",
                                  "safety", "close", "error", "encrypted", "dupes", "with_profile", "with_settings")] + \
             [f"up.{k}" for k in ("title", "current", "no_hash", "download", "manual", "notes_web", "see_notes")]
    for lang in ["es", "en", "de", "zh", "fr"]:
        b = _bloque(s, lang)
        faltan = [k for k in claves if f"'{k}'" not in b]
        assert not faltan, f"{lang}: {faltan}"


def test_e2_la_hoja_modal_queda_por_encima_de_ajustes():
    """Se abre desde Ajustes (z-index 9500): con menos, el diálogo salía debajo y no se veía."""
    css = (SRC / "styles/index.css").read_text(encoding="utf-8")
    z_cfg = int(re.search(r"\.cfg-overlay \{[^}]*z-index:\s*(\d+)", css).group(1))
    z_sheet = int(re.search(r"\.sheet-overlay \{[^}]*z-index:\s*(\d+)", css).group(1))
    assert z_sheet > z_cfg


def test_modo_agente_conectado_al_chat_con_claves_i18n():
    chat = (SRC / "components/Chat.jsx").read_text(encoding="utf-8")
    assert "runAgent(" in chat and "ag.menu_on" in chat and "checkbox:true,checked:agentMode()" in chat
    assert "setAgentMode(!agentMode())" in chat and "<ItemMenu" in chat
    menu = (SRC / "components/ItemMenu.jsx").read_text(encoding="utf-8")
    assert 'it.checkbox ? "menuitemcheckbox"' in menu and "aria-checked={it.checked}" in menu
    st = (SRC / "stores/agent.js").read_text(encoding="utf-8")
    assert "/api/agent/jobs" in st and "/approve" in st and "/cancel" in st
    s = i18n_text()
    claves = ["working", "done", "steps", "approve_title", "deny", "allow", "cancel", "no_model", "cancelled", "no_text", "toggle", "toggle_title"]
    for lang in ["es", "en", "de", "zh", "fr"]:
        b = _bloque(s, lang)
        assert not [k for k in claves if f"'ag.{k}'" not in b] and "'side.tools'" in b, lang


def test_f51_enlaces_blank_con_rel_y_login_sin_texto_suelto():
    import re as _re
    malos = []
    for f in (SRC / "components").glob("*.jsx"):
        for n, linea in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if 'target="_blank"' in linea and "rel=" not in linea:
                # la etiqueta puede seguir en líneas siguientes: se mira la apertura completa
                txt = f.read_text(encoding="utf-8")
                ini = txt.rfind("<a", 0, txt.find(linea))
                if "rel=" not in txt[ini: txt.find(">", txt.find(linea))]:
                    malos.append(f"{f.name}:{n}")
    assert not malos, malos
    assert "Acepto los" not in (SRC / "components/Login.jsx").read_text(encoding="utf-8")
    assert _re.search(r"login\.accept_pre", (SRC / "components/Login.jsx").read_text(encoding="utf-8"))


def test_f52_auditoria_de_botones_sin_nombre_esta_en_npm_test():
    assert (SRC.parent / "scripts/a11y-audit.mjs").exists() and (SRC.parent / "test/a11y.test.mjs").exists()


# ── E3: Almacenamiento y Privacidad en Ajustes ───────────────────────────────
def test_ajustes_tiene_almacenamiento_y_privacidad():
    sp = (SRC / "components/SettingsPanel.jsx").read_text(encoding="utf-8")
    assert "id: 'storage'" in sp and "id: 'privacy'" in sp
    assert "<StorageSettings />" in sp and "<PrivacySettings onGo={setSection} />" in sp


def test_secciones_usan_los_endpoints_reales():
    st = (SRC / "components/StorageSettings.jsx").read_text(encoding="utf-8")
    pv = (SRC / "components/PrivacySettings.jsx").read_text(encoding="utf-8")
    for u in ("/api/storage/report", "/api/storage/open-folder", "/api/storage/prune-backups", "/api/files/root", "/api/backup/export"):
        assert u in st, u
    # UI-30 retira la gestión de versiones de Ajustes, conservando las rutas de retención.
    routes = (SRC.parent.parent / "backend/app/routes/files.py").read_text(encoding="utf-8")
    assert "/api/files/checkpoints" not in st and "/api/files/storage/clean" not in st
    for route in ('@router.get("/storage")', '@router.post("/storage/clean")', '@router.get("/checkpoints")'):
        assert route in routes
    for u in ("/api/network/log", "/api/security/overview", "/api/support/preview", "/api/support/save"):
        assert u in pv, u


def test_claves_i18n_de_almacenamiento_y_privacidad_en_los_5_idiomas():
    import re
    txt = i18n_text()
    usadas = set()
    for f in ("StorageSettings.jsx", "PrivacySettings.jsx"):
        usadas |= set(re.findall(r"t\('([a-z_.]+)'\)", (SRC / "components" / f).read_text(encoding="utf-8")))
    usadas |= {"settings.storage", "settings.privacy"}
    for k in usadas:
        assert txt.count(f"'{k}':") == 6, f"{k}: {txt.count(f'{k!r}:')} idiomas"


# ── E3: paleta de comandos ───────────────────────────────────────────────────
def test_paleta_cableada_en_app_y_chat():
    app = (SRC / "App.jsx").read_text(encoding="utf-8")
    cmds = (SRC / "services/commands.js").read_text(encoding="utf-8")       # PMN-017: el atajo vive en el registro único de comandos
    assert "'Primary+K'" in cmds and "commandRegistry.handleKey" in app and "<CommandPalette" in app
    assert "palette:force-model" in (SRC / "components/Chat.jsx").read_text(encoding="utf-8")
    pal = (SRC / "components/CommandPalette.jsx").read_text(encoding="utf-8")
    for a in ('role="dialog"', 'aria-modal="true"', 'role="combobox"', 'role="listbox"', 'role="option"'):
        assert a in pal, a


def test_paleta_solo_ofrece_acciones_reales():
    """No debe haber entradas para comandos que no existen (/compact, /init no están implementados)."""
    pal = (SRC / "components/CommandPalette.jsx").read_text(encoding="utf-8")
    assert "/compact" not in pal and "/init" not in pal
    assert "run: undoLast" in pal and "import('./RestoreReview.jsx').then(m=>m.review(conv))" in pal
    review = (SRC / "components/RestoreReview.jsx").read_text(encoding="utf-8")
    assert "/api/files/checkpoints" in review and "activeConvId()!==conv" in review
    for ep in ("/api/models/ollama", "/api/commands"):
        assert ep in pal, ep


def test_claves_i18n_de_la_paleta_en_los_5_idiomas():
    import re
    txt = i18n_text()
    pal = (SRC / "components/CommandPalette.jsx").read_text(encoding="utf-8")
    claves = set(re.findall(r"t\('([a-z_.]+)'\)", pal)) | set(re.findall(r"'(pal\.[a-z_]+)'", pal))
    claves = {k for k in claves if not k.endswith("_")}                 # «pal.tab_» es un prefijo: las pestañas se comprueban abajo
    claves |= {f"pal.tab_{k}" for k in ("all", "artifacts", "sessions", "code", "projects", "scheduled")}
    for k in claves:
        assert txt.count(f"'{k}':") + txt.count(f'"{k}":') == 6, k


# ── E3: cola, pegado largo, acciones del último mensaje y guía ───────────────
def test_composer_cola_y_pegado_largo_cableados():
    chat = (SRC / "components/Chat.jsx").read_text(encoding="utf-8")
    assert "onPaste={onPaste}" in chat and "shouldAttachPaste" in chat and "enqueue(" in chat
    assert "setQueue([])" in chat.split("function cancel()")[1][:80], "parar debe vaciar la cola"


def test_acciones_del_ultimo_mensaje_no_se_ofrecen_con_adjuntos():
    store = (SRC / "stores/chat.js").read_text(encoding="utf-8")
    fn = store.split("export function canRedoLast()")[1].split("}\n")[0]
    assert "attachments" in fn and "isStreaming" in fn, "regenerar con adjuntos los perdería"
    mb = (SRC / "components/MessageBubble.jsx").read_text(encoding="utf-8")
    assert "chat:regenerate" in mb and "chat:edit-last" in mb


def test_i18n_de_guia_cola_y_acciones_en_los_5_idiomas():
    import re
    txt = i18n_text()
    claves = {"settings.guide", "chat.queued", "chat.queue_remove", "chat.pasted", "chat.chars", "chat.paste_cut", "mb.regenerate", "mb.edit_resend"}
    g = (SRC / "components/GuideSettings.jsx").read_text(encoding="utf-8")
    claves |= {f"guide.{x}" for x in re.findall(r"id: '(ex\d)'", g) for x in (x + "_t", x + "_d")}
    claves |= {"guide.title", "guide.sub", "guide.try", "guide.limits_t", "guide.ex1_p"} | {f"guide.l{i}" for i in range(1, 6)}
    for k in claves:
        assert txt.count(f"'{k}':") == 6, k
