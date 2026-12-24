import { researchOpen, run } from './stores/research.js'
import Toaster, { toast } from './components/Toaster.jsx'
import './styles/controls.css'
import { readDisplay, applyDisplay, watchDisplay, screenKey, readSystemPrefs, watchSystemPrefs, resolvePrefs, applyPrefs } from './services/display.js'
import { syspref } from './stores/syspref.js'
const FieldBg = lazy(() => import('./components/FieldBg.jsx'))
import { shouldUseField } from './stores/bgstyles'
import { cssGradient, huesFromTheme } from './services/field.js'
import { startAlertWatch } from './services/alertWatch.js'
import { alertPrefs, bgStyle, orbsOn, design, designAtLeast, designClasses, effectiveBgStyle, accent, ACCENTS, animationsOn, compactMode, reduceTransparency, theme, orbPalette, orbSpeed, orbIntensity, orbSize, orbCustom, orbColors, hydrateFromBackend, migrateColorTheme, soundOn, soundVolume, soundLevel, soundBackground, colorTheme, uiScale as S_uiScale, renderQuality as S_quality, fluidity as S_fluidity, voiceAutoModel } from './stores/settings'
import { ensureVoiceModel } from './services/voice.js'
import { createSignal, onMount, onCleanup, createEffect, Show, lazy, Suspense, on } from 'solid-js'
import { on as onBus } from './stores/events.js'
import axios from 'axios'

import TitleBar      from './components/TitleBar.jsx'
import { session, authRequired, authChecked, checkAuth, showLogin, setShowLogin } from './stores/auth'
const Sidebar = lazy(() => import('./components/Sidebar.jsx'))
import TopBar        from './components/TopBar.jsx'
import Chat          from './components/Chat.jsx'
// Carga diferida de los paneles pesados: al abrir Andromeda se cargaba TODO
// (analíticas con sus gráficos, laboratorio, explorador de modelos) aunque el
// usuario solo fuera a chatear. Cada panel se descarga la primera vez que se
// abre, no antes.
// Pantallas condicionales (inicio de sesión, convertir chat): ~11 KB de fuente que no hacen falta en la primera pintura.
const Login         = lazy(() => import('./components/Login.jsx'))
const ConvertDialog = lazy(() => import('./components/ConvertDialog.jsx'))
const StatsPanel     = lazy(() => import('./components/StatsPanel.jsx'))
const AnalyticsPanel = lazy(() => import('./components/AnalyticsPanel.jsx'))
const LabPanel       = lazy(() => import('./components/LabPanel.jsx'))
const SettingsPanel  = lazy(() => import('./components/SettingsPanel.jsx'))
const ProjectsPanel  = lazy(() => import('./components/ProjectsPanel.jsx'))
const ArtifactsPanel = lazy(() => import('./components/ArtifactsPanel.jsx'))
const CustomizePanel = lazy(() => import('./components/CustomizePanel.jsx'))
const CodeView       = lazy(() => import('./components/CodeView.jsx'))
const ChatsListPanel = lazy(() => import('./components/ChatsListPanel.jsx'))
const DiagnosticsPanel = lazy(() => import('./components/DiagnosticsPanel.jsx'))
const DiagnosticGate = lazy(() => import('./components/DiagnosticGate.jsx'))
const AdvDiagTabs = lazy(() => import('./components/advanced-diagnostics/DiagnosticsTabs.jsx'))   // ADV-DIAG
const FilePreview = lazy(() => import('./components/FilePreview.jsx'))
const OverviewPlayer = lazy(() => import('./components/OverviewPlayer.jsx'))
const ResearchPanel = lazy(() => import('./components/ResearchPanel.jsx'))
const SidePanel = lazy(() => import('./components/SidePanel.jsx'))
const Dock = lazy(() => import('./components/Dock.jsx'))
import Start          from './components/Start.jsx'
import { decideStart } from './services/startstate.js'
import { refreshHardware } from './stores/hardware.js'
import { loadEdition, isPro as isProEd, analyticsAvailable as analyticsAvail, checkDiagnostics } from './stores/edition.js'
import { t, lang, hydrateLangFromBackend } from './stores/i18n.js'
import ErrorBoundary from './components/ErrorBoundary.jsx'
import SchedulesHost from './components/SchedulesHost.jsx'
import { hydrateConversationsFromBackend, newConversation, activateKind, activeConvId, setDefaultKind, chatState, setPrivateMode } from './stores/chat.js'
import { sidePanelOpen, sidePanelPinned } from './stores/sidepanel.js'
import { codeCfg, agentRun, setAgentRun } from './stores/agent.js'
import { setLastSample } from './stores/framePacing.js'
import { clientLog } from './services/clientlog.js'
import { emptyRun } from './services/agentRun.js'
import { convertId } from './stores/convert.js'
// PERF: el asistente de importación solo se abre a petición; va en su propio trozo.
const ImportWizard = lazy(() => import('./components/ImportWizard.jsx'))
import { importWizardOpen } from './stores/importwizard.js'
import { closePreview } from './stores/preview.js'
import { hexToP3, supportsWideGamut } from './services/glass.js'
import { tweenAccent } from './services/accenttween.js'
import { measureRefresh, resolveFps, applyFps, cleanFps, DUR, UNMOUNT_AFTER, createRefreshTracker } from './services/motion.js'
import { applyThemeVars, isFlatTheme, THEME_VAR_NAMES, COLOR_THEMES } from './services/colorthemes.js'
import { stopEverything } from './services/emergency.js'
import { registry as commandRegistry } from './services/commands.js'
import { cancelAgent } from './stores/agent.js'
import { appMode, setAppMode, modeHome } from './stores/appMode.js'
import { transmute, rememberPointer, changedKey } from './services/transmute.js'
import { installFocusTrap } from './services/focustrap.js'
import { configureSound, playSound, unlockAudioOnGesture } from './services/sound.js'
import LiveRegion from './components/LiveRegion.jsx'
import CloseGuard from './components/CloseGuard.jsx'
const PmnHub = lazy(() => import('./components/PmnHub.jsx'))
const CommandPalette = lazy(() => import('./components/CommandPalette.jsx'))

// PMN-031/032: «Compatibilidad y primeros pasos». Sin tecla por defecto (el teclado ya está lleno y varía por layout): paleta/menú/evento.
try { commandRegistry.register({ id: 'app.hub.open', titleKey: 'pmn.hub_title', group: 'app', scope: 'app', bindings: [], keywords: ['compat', 'ayuda', 'help', 'onboarding'] }) } catch { /* ya registrado (recarga en caliente) */ }

function App() {
  const [hubOpen, setHubOpen] = createSignal(false)
  onMount(() => { const open = () => setHubOpen(true); window.addEventListener('andromeda:open-hub', open); onCleanup(() => window.removeEventListener('andromeda:open-hub', open)) })
  // PMN-027: preferencias del sistema (tema, movimiento, contraste, transparencia) con override de la persona; se siguen en caliente
  const [sysP, setSysP] = createSignal(readSystemPrefs())
  const [screen, setScreen] = createSignal(screenKey(window))
  const prefs = () => resolvePrefs({ ...syspref(), legacyTheme: theme() }, sysP())
  onMount(() => { const stop = watchSystemPrefs(window, setSysP); onCleanup(stop) })
  createEffect(() => applyPrefs(document, prefs()))
  // Sonidos: la configuración se sincroniza con los ajustes; el de arranque
  // espera al primer gesto si el sistema bloquea el audio automático.
  // Resolución y calidad: el nivel (1080p/2K/4K) sale de la pantalla real; el usuario puede fijar escala y calidad
  {
    const apply = () => applyDisplay(document, readDisplay(), { uiScale: S_uiScale(), quality: S_quality(), textScale: prefs().textScale })
    createEffect(apply)
    window.addEventListener('resize', apply)
    // PMN-027: cambio de monitor / de zoom del sistema; la observación del DPR se REARMA tras cada cambio y se vuelve a medir el refresco
    const stopWatch = watchDisplay(window, () => { apply(); setScreen(screenKey(window)) })
    onCleanup(() => { stopWatch(); window.removeEventListener('resize', apply) })
  }
  // Fluidez: se mide una vez la frecuencia real de la pantalla y se aplica el perfil (60/120) elegido
  {
    const [hz, setHz] = createSignal(60)
    // La primera medida se hace durante el arranque, con la ventana aún oculta o tras la animación: WebKit limita
    // requestAnimationFrame a 30 Hz en ventanas no visibles y la app se quedaba en «30 Hz» para siempre. Se vuelve a medir
    // al verse y al enfocar la ventana, y vale la medida más alta (la frecuencia real de la pantalla no baja sola).
    onMount(() => {
      const tracker = createRefreshTracker()     // PMN-027: el máximo vale solo para la pantalla actual; al cambiar de monitor se empieza de cero
      let pending = null
      const medir = () => {
        if (document.visibilityState !== 'visible') { pending = null; return }
        const key = screenKey(window)
        if (pending?.key === key) return
        const sample = { key }
        pending = sample
        measureRefresh(1000, undefined, undefined, stats => {
          if (!stats || pending !== sample || document.visibilityState !== 'visible' || screenKey(window) !== key) return
          setLastSample(stats)
          document.body.classList.toggle('slow-frames', stats.fps < 45)
          clientLog('pantalla · fluidez', '', stats)
        }).then(v => {
          if (pending === sample && screenKey(window) === key) setHz(tracker.observe(v, key))
        }).finally(() => { if (pending === sample) pending = null })
      }
      medir()
      const timer = setTimeout(medir, 2500)
      let interactionTimer
      const afterInput = () => { interactionTimer = setTimeout(medir, 1100) }
      window.addEventListener('pointerdown', afterInput, { once: true, passive: true })
      document.addEventListener('visibilitychange', medir)
      window.addEventListener('focus', medir)
      onCleanup(() => {
        pending = null
        clearTimeout(timer)
        clearTimeout(interactionTimer)
        window.removeEventListener('pointerdown', afterInput)
        document.removeEventListener('visibilitychange', medir)
        window.removeEventListener('focus', medir)
      })
      createEffect(on(screen, medir, { defer: true }))  // cambio de pantalla → se vuelve a medir
    })
    createEffect(() => applyFps(document, resolveFps(cleanFps(S_fluidity()), hz())))
  }
  // Entrar en un chat de Chat o de Code fija el modo; el resto de páginas lo conservan (Proyectos, Artefactos, Personalizar…).
  createEffect(() => { const tb = activeTab(); if (tb === 'chat' || tb === 'code') setAppMode(tb) })
  // VIS-04: contexto de densidad (Code es más denso en 1.2)
  createEffect(() => { document.body.dataset.ctx = appMode() === 'code' ? 'code' : 'chat' })
  onMount(() => { window.addEventListener('pointerdown', rememberPointer, { passive: true }); onCleanup(() => window.removeEventListener('pointerdown', rememberPointer)); unlockAudioOnGesture(); setTimeout(() => playSound('ready'), 400) })
  createEffect(() => {
    document.body.classList.toggle('no-anim', !animationsOn() || prefs().reduceMotion)
    document.body.classList.toggle('compact', compactMode())
    document.body.dataset.density = compactMode() ? 'compact' : 'comfortable'
    document.body.classList.toggle('reduce-transparency', reduceTransparency() || prefs().reduceTransparency)
  })

  // Idioma: aplica el guardado (UI + idioma de las IAs en backend) al arrancar
  createEffect(() => {
    document.documentElement.lang = lang()
  })
  // VIS-09: el foco no sale de un diálogo modal abierto y vuelve a su sitio al cerrarlo
  onMount(() => { const ft = installFocusTrap(document); onCleanup(() => ft.dispose()) })
  // Dictado: el modelo se baja solo una vez, en segundo plano, mientras el ajuste «Descargar el modelo de voz automáticamente» siga activo
  onMount(() => { setTimeout(() => { if (voiceAutoModel()) ensureVoiceModel() }, 4000) })

  // Atajos de teclado: UN solo listener que despacha al registro de comandos (PMN-017/018, services/commands.js + keymap.js).
  //   Primary+K → paleta · Primary+, → ajustes · Esc → cierra ajustes · Primary+Mayús+. → detener todo
  //   Primary = ⌘ en macOS y Ctrl en Windows/Linux. Aprobar efectos NO tiene tecla global.
  onMount(() => {
    const unbind = commandRegistry.bindHandlers({
      'app.emergency.stop': () => { cancelAgent(); stopEverything() },                                   // 18.3 «detener todo»
      'app.settings.close': () => closeSettings(),
      'app.hub.open': () => setHubOpen(true),
      'app.palette.toggle': () => setPaletteOpen(o => { if (!o) playSound('palette'); return !o }),
      'app.settings.toggle': () => { if (settingsOpen()) closeSettings(); else openSettings('general') },
    })
    try { commandRegistry.loadProfile() } catch { /* perfil de teclas guardado: si no se puede leer, defaults */ }
    import('./services/keybindingsfile.js').then((m) => m.applyKeybindingsFile(commandRegistry)).catch(() => {})   // CC-27: keybindings.json del usuario
    const onKey = (e) => { commandRegistry.handleKey(e, { settingsOpen: settingsOpen(), settingsClosing: settingsClosing(), paletteOpen: paletteOpen() }) }
    window.addEventListener('keydown', onKey)
    setTimeout(() => { import('./components/CommandPalette.jsx').catch(() => {}) }, 1200)   // precarga: que Ctrl/Cmd+K abra al instante y no pierda lo que se teclea
    onCleanup(() => { window.removeEventListener('keydown', onKey); unbind() })
  })

  // Botones liquid glass: su propio color/forma/brillo, independientes del tema de color

  // Tema claro/oscuro + incógnito. UN solo efecto: el cambio de tema, de tema de color, de acento o de incógnito se hace dentro de la misma
  // transmutación (mezcla continua de las variables), de modo que todo cambia a la vez y al mismo ritmo.
  let _themeKey = null
  let _prevInc = null
  createEffect(() => {
    const t = prefs().theme   // PMN-027: system|light|dark con override; sin override sigue el ajuste de tema de siempre
    const inc = incognito()
    const key = [t, design(), accent(), colorTheme(), inc].join('|')
    const first = _themeKey === null
    const changed = !first && key !== _themeKey
    _themeKey = key
    const apply = () => { document.body.classList.toggle('incognito', inc); applyTheme(t) }
    if (changed) transmute(apply); else apply()
    if (!first && _prevInc !== null && inc !== _prevInc) playSound(inc ? 'incognito_on' : 'incognito_off')   // SND-04
    _prevInc = inc
  })
  let _prevAccent = null
  function applyTheme(t) {
    // Incógnito: siempre oscuro, grafito y sin acento de color (las variables en línea del tema de color y del acento ganarían a la hoja de estilos, por eso se neutralizan aquí)
    const inc = incognito()
    if (inc) t = 'dark'
    document.body.classList.toggle('theme-light', t === 'light')
    document.body.classList.toggle('theme-dark', t === 'dark')
    // Diseño 1.1 (inspirado en macOS), en claro u oscuro
    for (const c of ['design-10', 'design-11', 'design-12']) document.body.classList.toggle(c, designClasses(design()).includes(c))
    document.body.classList.remove('theme-macos')
    // Color de acento del 1.1 (variables que usan selección, burbujas y botones)
    const ac = ACCENTS.find(a => a.id === accent()) || ACCENTS[0]
    const b = document.body.style
    // El acento (y con él el color de los botones principales) vale en los dos diseños.
    // En la transmutación se interpola desde el acento anterior (no salta); fuera de ella se aplica directo.
    const putAccent = (hex) => {
      const final = hex === ac.color
      b.setProperty('--accent', hex)
      b.setProperty('--accent-fill', final ? (ac.fill || ac.color) : hex)
      // Acento en gama ancha (Display P3) donde la pantalla lo admite
      b.setProperty('--accent-vivid', final ? ((supportsWideGamut() && hexToP3(ac.color)) || ac.color) : hex)
      if (designAtLeast('1.1')) b.setProperty('--blue', hex); else b.removeProperty('--blue')
    }
    const prevAc = _prevAccent
    _prevAccent = ac.color
    if (inc) { b.setProperty('--accent', '#98989d'); b.setProperty('--accent-fill', '#505054'); b.setProperty('--accent-vivid', '#98989d'); b.setProperty('--blue', '#98989d') }
    else if (prevAc && prevAc !== ac.color && document.documentElement.classList.contains('transmuting')) tweenAccent(prevAc, ac.color, 780, putAccent)
    else putAccent(ac.color)
    // Tema de color (tinte de superficies); inline en body gana a las clases de tema y diseño
    if (inc) { for (const n of THEME_VAR_NAMES) document.body.style.removeProperty(n) }
    else applyThemeVars(document.body, colorTheme(), t === 'light' ? 'light' : 'dark')
    document.body.dataset.colorTheme = colorTheme()
    document.body.classList.toggle('theme-flat', isFlatTheme(colorTheme()))   // «Plano»: sin fondo animado ni cristal (ui12.css)
    // Sobre amarillo o verde claros el texto blanco no se lee
    document.body.classList.toggle('accent-light', ['yellow', 'green'].includes(ac.id))
  }

  // Paleta de orbes + velocidad + intensidad (variables CSS en :root)
  const ORB_KEYS = ['aurora','ocean','sunset','forest','mono','galaxy']
  // Convierte un hex (#rrggbb) a "r, g, b" para usarlo en rgba()
  const hexToRgb = (hex) => {
    const h = (hex || '').replace('#','')
    const n = parseInt(h.length === 3 ? h.split('').map(c=>c+c).join('') : h, 16)
    return `${(n>>16)&255}, ${(n>>8)&255}, ${n&255}`
  }
  let _orbKey = null
  createEffect(() => {
    const p = orbPalette()
    const custom = orbCustom()
    const colors = custom ? orbColors() : null
    // Un cambio de paleta o de colores propios se mezcla (las --orb-N están registradas con @property); la primera pintura, no.
    const key = [p, custom, colors ? colors.join(',') : ''].join('|')
    const animar = changedKey(_orbKey, key)
    _orbKey = key
    const aplicar = () => {
      // Si hay colores custom activos, ningún preset de paleta
      ORB_KEYS.forEach(k => document.body.classList.toggle(`orb-${k}`, !custom && k === p))
      document.body.classList.toggle('orb-custom', custom)
      const r = document.documentElement
      if (custom) {
        r.style.setProperty('--orb-1', hexToRgb(colors[0]))
        r.style.setProperty('--orb-2', hexToRgb(colors[1]))
        r.style.setProperty('--orb-3', hexToRgb(colors[2]))
      } else {
        r.style.removeProperty('--orb-1')
        r.style.removeProperty('--orb-2')
        r.style.removeProperty('--orb-3')
      }
    }
    if (animar) transmute(aplicar); else aplicar()
    const root = document.documentElement
    root.style.setProperty('--orb-speed', String(orbSpeed()))
    root.style.setProperty('--orb-intensity', String(orbIntensity()))
    root.style.setProperty('--orb-size', String(orbSize()))
  })

  // Fondo «Andromeda Field» (services/field.js): lienzo WebGL2 sobre un degradado estático OKLCH (primera pintura y respaldo).
  // `localStorage.andromeda_bg_engine` = 'css' deja solo el degradado estático.
  const [bgEngineLost, setBgEngineLost] = createSignal(false)
  const showBackground = () => orbsOn() && !isFlatTheme(colorTheme())
  // Tonos del fondo: los del tema; si se tocaron los colores propios, esos (el tema de Andromeda trae la colorimetría fija)
  const bgHues = () => {
    const th = COLOR_THEMES.find(c => c.id === colorTheme())
    const own = orbCustom() ? orbColors() : null
    const edited = own && th && own.join(',').toLowerCase() !== th.orbs.join(',').toLowerCase()
    return huesFromTheme(edited ? 'custom' : colorTheme(), own || th?.orbs)
  }
  const staticBg = () => cssGradient(bgHues(), theme() === 'light' ? 'light' : 'dark', incognito())
  const bgEngineOn = () => {
    let forced = null
    try { forced = localStorage.getItem('andromeda_bg_engine') } catch { forced = null }
    return shouldUseField({ webgl2: typeof WebGL2RenderingContext !== 'undefined', forced, lost: bgEngineLost() })
  }

  const [activeTab, setActiveTab]   = createSignal('chat')
  const [mainEl, setMainEl] = createSignal(null)   // área principal: el dock reserva su espacio ahí
  let _firstTab = true
  // SND-04: cambiar de página no suena (mapa B.3: «Nunca»)
  // El progreso del agente pertenece a la conversación: desde el 16-dic `agentRun()` ya es el de la conversación abierta (stores/agent.js),
  // así que cambiar de chat ni arrastra el «Paso 3 de 3» de otra ni borra el de una tarea que sigue en marcha.
  // Chat y Code tienen historiales separados: al cambiar de pestaña se pasa a una conversación del tipo que toca.
  createEffect(on(activeTab, (tab) => {
    if (tab !== 'chat' && tab !== 'code') return
    const want = tab === 'code' ? 'code' : 'chat'
    setDefaultKind(want, want === 'code' ? () => codeCfg() : null)
    activateKind(want)
  }))
  // El zoom puede estrechar el área útil sin cambiar window.innerWidth.
  // La preferencia de escritorio sobrevive a una visita a la vista compacta.
  const [compact, setCompact] = createSignal(false)
  const [desktopOpen, setDesktopOpen] = createSignal(true)
  const [compactOpen, setCompactOpen] = createSignal(false)
  const sidebarOpen = () => compact() ? compactOpen() : desktopOpen()
  const setSidebarOpen = next => compact() ? setCompactOpen(next) : setDesktopOpen(next)
  onMount(() => {
    const observer = new ResizeObserver(([entry]) => {
      const narrow = entry.contentRect.width < 700
      if (narrow !== compact()) {
        setCompactOpen(false)
        setCompact(narrow)
      }
    })
    observer.observe(document.body)
    onCleanup(() => observer.disconnect())
  })
  createEffect(on(activeTab, () => setCompactOpen(false), { defer: true }))
  // El lateral reserva su espacio una sola vez. El centro del contenido parte
  // de su posición visible, incluso si se invierte la transición a mitad.
  let slide
  const toggleSidebar = next => {
    const page = mainEl()?.querySelector(':scope > .page-enter')
    const animate = page?.animate && !document.body.classList.contains('no-anim') && !prefs().reduceMotion
      && !matchMedia('(prefers-reduced-motion: reduce)').matches
    const center = () => { const r = page.getBoundingClientRect(); return r.left + r.width / 2 }
    const before = animate && center()
    slide?.cancel()
    setSidebarOpen(next)
    if (!animate || !page.isConnected) return
    const shift = before - center()
    if (Math.abs(shift) < 1) return
    const easing = getComputedStyle(page).getPropertyValue('--curve-panel').trim() || 'ease'
    slide = page.animate([{ translate: shift + 'px 0' }, { translate: '0px 0' }],
      { duration: sidebarOpen() ? DUR.drawer : DUR.exit, easing })
    slide.onfinish = () => { slide = null }
  }
  onCleanup(() => slide?.cancel())
  const [incognito, setIncognito]   = createSignal(false)
  // SND-03
  createEffect(() => configureSound({ level: soundOn() ? soundLevel() : 'off', volume: soundVolume(), background: soundBackground(), incognito: !!incognito?.() }))
  const [settingsOpen, setSettingsOpen] = createSignal(false)
  const [paletteOpen, setPaletteOpen] = createSignal(false)
  const [settingsClosing, setSettingsClosing] = createSignal(false)
  const [settingsSection, setSettingsSection] = createSignal('general')
  function openSettings(section = 'general') { if (!settingsOpen()) playSound('panel_open'); setSettingsSection(section); setSettingsOpen(true) }
  onMount(() => { const off = onBus('open-settings', (sec) => openSettings(sec || 'general')); onCleanup(off) })
  function closeSettings() {
    if (settingsClosing()) return
    setSettingsClosing(true)
    setTimeout(() => { setSettingsOpen(false); setSettingsClosing(false) }, UNMOUNT_AFTER)
  }

  // Consola de diagnóstico: cada cambio de pantalla / conversación / ajuste de la interfaz queda registrado
  createEffect(on(activeTab, (v, prev) => clientLog('pantalla · pestaña', '', { de: prev ?? null, a: v })))
  createEffect(on([settingsOpen, settingsSection], ([o, sec]) => clientLog(o ? 'pantalla · ajustes abiertos' : 'pantalla · ajustes cerrados', '', { seccion: sec }), { defer: true }))
  createEffect(on(activeConvId, (v, prev) => clientLog('chat · conversación activa', '', { de: prev ?? null, a: v }), { defer: true }))
  createEffect(on(incognito, v => { setPrivateMode(v); clientLog('pantalla · incógnito', '', { activo: v }) }, { defer: true }))
  createEffect(on(sidebarOpen, (v) => clientLog('pantalla · barra lateral', '', { abierta: v }), { defer: true }))
  createEffect(on(theme, (v, prev) => clientLog('pantalla · tema', '', { de: prev ?? null, a: v })))
  createEffect(on(paletteOpen, (v) => clientLog('pantalla · paleta de comandos', '', { abierta: v }), { defer: true }))
  createEffect(on(agentRun, (r, prev) => { if (r?.status !== prev?.status) clientLog('agente · estado', '', { de: prev?.status ?? null, a: r?.status, pasos: r?.steps?.length ?? 0 }) }, { defer: true }))

  const [showOnboarding, setShowOnboarding] = createSignal(false)
  const [startReminder, setStartReminder] = createSignal(false)   // BOOT-04: recordatorio no intrusivo tras saltar Start

  onMount(() => {
    checkAuth()
    refreshHardware()
    loadEdition()
  })

  // ¿Debe mostrarse el panel de diagnóstico? Actualiza una señal reactiva, así
  // el menú se entera cuando llega la respuesta (una variable global no basta:
  // el menú ya se ha renderizado para entonces).
  onMount(() => { checkDiagnostics() })

  // Avisos de Ajustes › General (respuesta fallida, poca memoria, Ollama desconectado)
  onMount(() => onCleanup(startAlertWatch({
    prefs: alertPrefs, toast, text: (kind) => t('alert.on_' + kind),
    chatVisible: () => !settingsOpen() && ['chat', 'code', 'artifacts'].includes(activeTab()),
    fetchSample: async () => (await axios.get('/api/system/sample')).data,
  })))

  // Rendimiento: en Windows, efectos de cristal más ligeros (WebView2 sufre más
  // con desenfoques grandes), y en todos los sistemas las animaciones de fondo
  // se pausan cuando la ventana no está visible.
  onMount(() => {
    document.body.classList.toggle('os-win', /Windows/i.test(navigator.userAgent))
    const vis = () => document.body.classList.toggle('app-hidden', document.hidden)
    document.addEventListener('visibilitychange', vis)
    onCleanup(() => document.removeEventListener('visibilitychange', vis))
  })

  // Abrir Configuración cierra la vista previa: si no, el archivo quedaba
  // encima tapando la ventana de ajustes.
  createEffect(() => { if (settingsOpen()) closePreview() })

  onMount(() => { const advGo = () => { closeSettings(); setActiveTab('diagnostics') }; window.addEventListener('adv-diag:go', advGo); onCleanup(() => window.removeEventListener('adv-diag:go', advGo)) })   // ADV-DIAG
  // "Usar" un prompt desde Configuración: cerrar ajustes e ir al chat.
  onMount(() => {
    const ir = () => { closeSettings(); setActiveTab('chat') }
    const abrir = (e) => openSettings(e.detail || 'general')
    const irA = (e) => { if (['artifacts', 'projects', 'customize'].includes(e.detail)) { closeSettings(); setActiveTab(e.detail) } }   // UI-06: «Ir a…» desde la guía
    window.addEventListener('andromeda:go-chat', ir)
    window.addEventListener('andromeda:go-tab', irA)
    window.addEventListener('andromeda:open-settings', abrir)
    onCleanup(() => { window.removeEventListener('andromeda:go-chat', ir); window.removeEventListener('andromeda:go-tab', irA); window.removeEventListener('andromeda:open-settings', abrir) })
  })

  // Enlaces externos → navegador del sistema. En la app de escritorio se
  // abrían dentro de la propia ventana, sin forma de volver atrás.
  onMount(() => {
    const setNativeGlass = () => document.body.classList.toggle('native-glass', !!window.pywebview && /Macintosh/.test(navigator.userAgent))
    setNativeGlass()
    window.addEventListener('pywebviewready', setNativeGlass, { once: true })
    const esEscritorio = /pywebview/i.test(navigator.userAgent) || window.pywebview != null
                         || window.__ANDROMEDA_DESKTOP__ === true
    const alClic = (e) => {
      const a = e.target?.closest?.('a[href]')
      if (!a) return
      const href = a.getAttribute('href') || ''
      if (!/^https?:\/\//i.test(href)) return
      if (new URL(href, location.href).origin === location.origin) return
      e.preventDefault()
      if (esEscritorio) {
        fetch('/api/system/open-url', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                        body: JSON.stringify({ url: href }) }).catch(() => {})
      } else {
        window.open(href, '_blank', 'noopener,noreferrer')
      }
    }
    document.addEventListener('click', alClic, true)
    onCleanup(() => document.removeEventListener('click', alClic, true))
  })

  onMount(async () => {
    // Rehidratar estado persistido en disco (tema, idioma, fondo, conversaciones).
    // En el binario de escritorio localStorage no persiste, así que esta es la
    // fuente fiable. Aplicamos antes de comprobar onboarding.
    await Promise.allSettled([
      hydrateFromBackend(),
      hydrateLangFromBackend(),
      hydrateConversationsFromBackend(),
    ])
    migrateColorTheme()   // ids antiguos guardados en disco (macOS / ninguno) → los actuales
    try {
      // BOOT-04: Start solo en el primer arranque. Lee la clave nueva (`start_done`) y la antigua (`onboarding_done`):
      // quien ya completó o saltó el Onboarding de versiones anteriores no lo repite (se migra a la nueva).
      const leer = async (k) => { try { return (await axios.get('/api/uistate/' + k)).data?.value ?? null } catch { return null } }
      const [startDone, onboardingDone] = await Promise.all([leer('start_done'), leer('onboarding_done')])
      let st = { ollama_reachable: false, installed_models: [], active_specialists: 0 }
      if (startDone !== 'done') { try { st = (await axios.get('/api/health/setup', { timeout: 8000 })).data } catch { /* backend lento */ } }
      const d = decideStart({ startDone, onboardingDone, ollama: !!st.ollama_reachable,
        hasModels: (st.installed_models || []).length > 0, hasActive: (st.active_specialists || 0) > 0 })
      if (d.write) { try { await axios.put('/api/uistate/start_done', { value: d.write }) } catch { /* se reintentará */ } }
      setShowOnboarding(d.show)
      setStartReminder(d.reminder)
    } catch {}
  })

  // Al cerrar el onboarding, recordarlo para no volver a mostrarlo cada arranque.
  const finishOnboarding = async (how = 'done') => {
    setShowOnboarding(false)
    setStartReminder(how === 'skipped')
    try { await axios.put('/api/uistate/start_done', { value: how === 'skipped' ? 'skipped' : 'done' }) } catch {}
  }

  return (
    <>
      {/* Fondo: degradado estático (al instante) y encima el lienzo animado, que entra con un fundido cuando pinta su primer fotograma */}
      <Toaster />
      <Show when={showBackground()}><div class="a2-static" data-style={effectiveBgStyle()} style={{ 'background-image': staticBg() }} aria-hidden="true" /></Show>
      <Show when={showBackground() && bgEngineOn()}>
        <Suspense fallback={null}><FieldBg style={effectiveBgStyle()} hues={bgHues} speed={orbSpeed} detail={orbIntensity} quality={S_quality}
          onFail={() => setBgEngineLost(true)} /></Suspense>
      </Show>

      <Show when={true}>
        <Show when={showOnboarding()}>
          <div class="start-layer">
            <ErrorBoundary name="start"><Start onDone={finishOnboarding} /></ErrorBoundary>
          </div>
        </Show>
        <Show when={startReminder() && !showOnboarding()}>
          <button class="start-reminder" onClick={() => setShowOnboarding(true)}>{t('start.reminder')}</button>
        </Show>

        <CloseGuard />   {/* PMN-020: cerrar con trabajo vivo pregunta */}
        <LiveRegion />   {/* PMN-028: hitos para lectores de pantalla (no por token) */}
        <div style="display:flex;flex-direction:column;height:100%;position:relative;z-index:1">
        <ErrorBoundary name="titlebar"><TitleBar /></ErrorBoundary>
        <Show when={authChecked() && ((authRequired() && !session()) || showLogin())}>
          <ErrorBoundary name="login"><Suspense fallback={null}><Login canClose={!authRequired() || !!session()} onClose={() => setShowLogin(false)} /></Suspense></ErrorBoundary>
        </Show>
        <Show when={(!authChecked() || !authRequired() || session()) && !showLogin()}>
        <div classList={{workspaces: ["projects","artifacts","code"].includes(activeTab()), "code-workspace": activeTab() === "code"}} style="display:flex;flex:1;min-height:0">
          <div class="enter-stagger enter-1 sidebar-slot" classList={{ collapsed: !sidebarOpen() }}>
            <ErrorBoundary name="sidebar"><Suspense fallback={null}><Sidebar
              activeTab={activeTab}
              setActiveTab={setActiveTab}
              open={sidebarOpen}
              setOpen={toggleSidebar}
              openSettings={() => setSettingsOpen(true)}
              openSearch={() => { playSound('palette'); setPaletteOpen(true) }}
            /></Suspense></ErrorBoundary>
          </div>

          <div style="flex:1;display:flex;flex-direction:column;min-width:0">
            <div class="enter-stagger enter-2" style="position:relative;z-index:40">
              <ErrorBoundary name="topbar"><TopBar
                activeTab={activeTab}
                setActiveTab={setActiveTab}
                incognito={incognito}
                setIncognito={setIncognito}
                sidebarOpen={sidebarOpen}
                setSidebarOpen={toggleSidebar}
              /></ErrorBoundary>
            </div>

            <main ref={setMainEl} class="enter-stagger enter-3" classList={{ 'sp-docked': sidePanelOpen() && sidePanelPinned() && (activeTab() === 'chat' || activeTab() === 'code') && chatState.messages.length > 0 }} style="flex:1;overflow:hidden;position:relative">
              {/* Suspense: los paneles se cargan bajo demanda, así que hace
                  falta algo que mostrar durante esa fracción de segundo. */}
              <Suspense fallback={
                <div style="display:flex;align-items:center;justify-content:center;height:100%">
                  <span class="spin" />
                </div>
              }>
              <Show when={activeTab() === 'chat'}>     <div class="page-enter" style="height:100%"><ErrorBoundary name="chat"><Chat incognito={incognito} onOpenModels={(sec) => openSettings(sec || 'models')} /></ErrorBoundary></div></Show>
              <Show when={activeTab() === 'chatlist'}> <div class="page-enter" style="height:100%"><ErrorBoundary name="chatlist"><ChatsListPanel onOpen={() => setActiveTab(modeHome(appMode()))} /></ErrorBoundary></div></Show>
              <Show when={activeTab() === 'projects'}> <div class="page-enter" style="height:100%"><ErrorBoundary name="projects"><ProjectsPanel onModels={() => openSettings('models')} mode={appMode()} onNewChat={(pid) => { newConversation(pid, appMode()); setActiveTab(modeHome(appMode())) }} onOpenChat={() => setActiveTab(modeHome(appMode()))} /></ErrorBoundary></div></Show>
              <Show when={activeTab() === 'artifacts'}><div class="page-enter" style="height:100%"><ErrorBoundary name="artifacts"><ArtifactsPanel mode={appMode()}  /></ErrorBoundary></div></Show>
              <Show when={activeTab() === 'customize'}><div class="page-enter" style="height:100%"><ErrorBoundary name="customize"><CustomizePanel /></ErrorBoundary></div></Show>
              <Show when={activeTab() === 'code'}>     <div class="page-enter" style="height:100%"><ErrorBoundary name="code"><CodeView incognito={incognito} onOpenModels={(sec) => openSettings(sec || 'models')} /></ErrorBoundary></div></Show>
              <Show when={activeTab() === 'lab' && isProEd()}>     <div class="page-enter" style="height:100%;overflow-y:auto"><ErrorBoundary name="lab"><LabPanel /></ErrorBoundary></div></Show>
              <Show when={activeTab() === 'stats' && isProEd()}>   <div class="page-enter" style="height:100%;overflow-y:auto"><ErrorBoundary name="stats"><StatsPanel /></ErrorBoundary></div></Show>
              <Show when={activeTab() === 'analytics' && analyticsAvail()}>   <div class="page-enter" style="height:100%;overflow-y:auto"><ErrorBoundary name="analytics"><AnalyticsPanel /></ErrorBoundary></div></Show>
              <Show when={activeTab() === 'diagnostics'}>  <div class="page-enter" style="height:100%;overflow-y:auto"><ErrorBoundary name="diagnostics"><DiagnosticGate><AdvDiagTabs><DiagnosticsPanel /></AdvDiagTabs></DiagnosticGate>{/* ADV-DIAG */}</ErrorBoundary></div></Show>
              </Suspense>
              {/* Dentro de <main>: queda siempre debajo de la barra superior (antes iba fijo a 62px y chocaba con «Sistema» en macOS) */}
              <Show when={(activeTab() === 'chat' || activeTab() === 'code') && chatState.messages.length > 0}>
                <ErrorBoundary name="sidepanel"><Suspense fallback={null}><SidePanel incognito={incognito} /></Suspense></ErrorBoundary>
              </Show>
              <Show when={activeTab() === 'code'}>
                <ErrorBoundary name="dock"><Suspense fallback={null}><Dock host={mainEl} /></Suspense></ErrorBoundary>
              </Show>
              <Show when={researchOpen() || run()}><ErrorBoundary name="research"><Suspense fallback={null}><ResearchPanel incognito={incognito} /></Suspense></ErrorBoundary></Show>
              <Show when={convertId()}><ErrorBoundary name="convert"><Suspense fallback={null}><ConvertDialog go={setActiveTab} /></Suspense></ErrorBoundary></Show>
              <Show when={importWizardOpen()}><ErrorBoundary name="importwizard"><Suspense fallback={null}><ImportWizard /></Suspense></ErrorBoundary></Show>
            </main>
          </div>
        </div>

        {/* Configuración como overlay (estilo Claude): cubre la app y blurea el fondo */}
        {/* Panel lateral de vista previa, a nivel raíz. Antes estaba dentro de
            la ventana de Configuración: solo existía con ella abierta, así que
            en Artefactos no se abría nada y al abrir Configuración aparecía
            el archivo tapándola. */}
        <ErrorBoundary name="filepreview"><Suspense fallback={null}><FilePreview /></Suspense></ErrorBoundary>
        <ErrorBoundary name="overview"><Suspense fallback={null}><OverviewPlayer /></Suspense></ErrorBoundary>
        <Show when={paletteOpen()}>
          <ErrorBoundary name="palette"><Suspense fallback={null}>
            <CommandPalette onClose={() => setPaletteOpen(false)} go={setActiveTab} openSettings={openSettings}
              incognito={incognito} setIncognito={setIncognito} analytics={analyticsAvail} />
          </Suspense></ErrorBoundary>
        </Show>

        <SchedulesHost />

        <Show when={hubOpen()}>
          <ErrorBoundary name="pmnhub"><Suspense fallback={null}><PmnHub onClose={() => setHubOpen(false)} openSettings={(s) => { setHubOpen(false); openSettings(s) }} /></Suspense></ErrorBoundary>
        </Show>

        <Show when={settingsOpen()}>
          <div class={`cfg-overlay${settingsClosing() ? ' closing' : ''}`} onClick={(e) => { if (e.target === e.currentTarget) closeSettings() }}>
            <div class={`cfg-modal${settingsClosing() ? ' closing' : ''}`} role="dialog" aria-modal="true" aria-label={t('settings.title')}>
              <button class="cfg-close" aria-label={t('common.close')} title={t('common.close')} onClick={closeSettings}>
                <svg width="16" height="16" viewBox="0 0 16 16"><path d="M2 2 L14 14 M14 2 L2 14" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>
              </button>
              <Suspense fallback={<div style="display:flex;align-items:center;justify-content:center;height:100%"><span class="spin" /></div>}>
                <ErrorBoundary name="settings"><SettingsPanel initialSection={settingsSection()} onClose={closeSettings} /></ErrorBoundary>
              </Suspense>
            </div>
          </div>
        </Show>
        </Show>
        </div>
      </Show>
    </>
  )
}

export default App
