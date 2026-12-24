/**
 * settings.js — Ajustes de UI compartidos, reactivos y persistentes.
 * Un signal por ajuste: cualquier componente que lo importe se actualiza al instante.
 *
 * Persistencia: localStorage (rápido) + backend en disco (fiable). En el binario
 * de escritorio (pywebview/WKWebView) localStorage NO persiste entre arranques,
 * así que respaldamos cada ajuste en /api/uistate, que escribe en disco. Al
 * arrancar, hydrateFromBackend() relee esos valores y rehidrata los signals.
 */
import { createSignal } from 'solid-js'
import { makeKeyedDebounce } from '../services/coalesce.js'
import { normalizeStyle } from './bgstyles.js'
import { DEFAULT_COLOR_THEME, COLOR_THEMES, migrateThemeId } from '../services/colorthemes.js'

// Registro de setters por clave, para poder rehidratar desde el backend.
const _setters = {}
let _hydrating = false   // evita reenviar al backend lo que viene del backend

function _putBackend(key, value) {
  try {
    fetch(`/api/uistate/${encodeURIComponent(key)}`, {
      method: 'PUT',
      keepalive: true, // el último ajuste también debe llegar al recargar o cerrar la pestaña
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ value }),
    }).catch(() => {})
  } catch {}
}
// Un slider dispara `input` decenas de veces/s: solo se envía el último valor de cada clave (300 ms sin cambios).
const _debounced = makeKeyedDebounce(_putBackend, 300)
function _saveToBackend(key, value) {
  if (_hydrating) return
  _debounced.push(key, value)
}
if (typeof window !== 'undefined') {
  window.addEventListener('pagehide', () => _debounced.flushAll())
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'hidden') _debounced.flushAll() })
}

function persisted(key, initial) {
  let v = initial
  try { v = JSON.parse(localStorage.getItem(key) ?? JSON.stringify(initial)) } catch { /* default */ }
  const [get, set] = createSignal(v)
  const setter = (nv) => {
    set(nv)
    try { localStorage.setItem(key, JSON.stringify(nv)) } catch { /* private mode */ }
    _saveToBackend(key, nv)
  }
  _setters[key] = (val) => { _hydrating = true; try { set(val) } finally { _hydrating = false } }
  return [get, setter]
}

/**
 * Rehidrata todos los ajustes desde el backend (disco). Llamar una vez al
 * arrancar la app. Sobrescribe los signals con lo guardado en disco, que en el
 * binario es la única fuente fiable.
 */
export async function hydrateFromBackend() {
  try {
    const r = await fetch('/api/uistate?exclude_chats=1')   // las conversaciones se hidratan aparte (stores/chat.js, resúmenes + carga perezosa)
    if (!r.ok) return
    const { state } = await r.json()
    if (!state || typeof state !== 'object') return
    for (const [key, val] of Object.entries(state)) {
      if (_setters[key] && val !== undefined && val !== null) {
        _setters[key](val)
        try { localStorage.setItem(key, JSON.stringify(val)) } catch {}
      }
    }
  } catch { /* sin backend (modo web): localStorage basta */ }
}

// General
export const [chassisOverride, setChassisOverride] = persisted('andromeda_chassis_override', '')   // '' = automático
export const [extMonitorPort, setExtMonitorPort] = persisted('andromeda_ext_monitor_port', 0)         // 0 = sin monitor externo
export const [advancedMode, setAdvancedMode]   = persisted('andromeda_advanced_mode', false)
export const [streamTokens, setStreamTokens]   = persisted('andromeda_stream', true)
export const [autoTitle, setAutoTitle]         = persisted('andromeda_auto_title', true)
export const [saveHistory, setSaveHistory]     = persisted('andromeda_save_history', true)
export const [showLatency, setShowLatency]     = persisted('andromeda_show_latency', true)
// Estilo de respuesta: normal | concise | explanatory | formal | friendly | tutor | custom (backend core/styles.py)
export const [responseStyle, setResponseStyle] = persisted('andromeda_response_style', 'normal')
export const [styleCustom, setStyleCustom]     = persisted('andromeda_style_custom', '')
export const [showThinking, setShowThinking]   = persisted('andromeda_show_thinking', true)
// Sugerencias de seguimiento tras cada respuesta (una llamada extra al modelo; desactivado por defecto)
export const [followUps, setFollowUps]         = persisted('andromeda_follow_ups', false)
export const [showBadges, setShowBadges]       = persisted('andromeda_show_badges', true)
export const [compactMode, setCompactMode]     = persisted('andromeda_compact', false)
// VIS-04: dos densidades con tokens (--dn-*). «compact» sustituye al interruptor binario; el ajuste antiguo
// `andromeda_compact` se conserva como espejo para el primer pintado y las instalaciones existentes.
export const DENSITIES = ['comfortable', 'compact']
export const density = () => (compactMode() ? 'compact' : 'comfortable')
export const setDensity = (d) => setCompactMode(d === 'compact')
export const [defaultParallel, setDefaultParallel] = persisted('andromeda_default_parallel', 'auto')
export const [temperature, setTemperature]     = persisted('andromeda_temperature', null)   // null = la que recomienda cada modelo

// ── Capacidades (toggles funcionales que gatean comportamiento en el backend) ──
// Memoria
export const [memAutogenerate, setMemAutogenerate]       = persisted('andromeda_mem_autogenerate', true)
export const [memConversationSearch, setMemConversationSearch] = persisted('andromeda_mem_conversation_search', true)
export const [memSensitive, setMemSensitive] = persisted('andromeda_mem_sensitive', true)
// General
export const [connectorSearch, setConnectorSearch]       = persisted('andromeda_connector_search', false)
export const [modelFallback, setModelFallback]           = persisted('andromeda_model_fallback', true)
// Instrucciones globales del usuario (Ajustes → Memoria): se envían con cada mensaje y el backend las añade al contexto
export const [customInstructions, setCustomInstructions] = persisted('andromeda_custom_instructions', '')
// Model Registry: servir el modelo promovido a producción
export const [serveProduction, setServeProduction]       = persisted('andromeda_serve_production', false)
// Visuales
export const [artifactsEnabled, setArtifactsEnabled]     = persisted('andromeda_artifacts_enabled', true)
export const [inlineViz, setInlineViz]                   = persisted('andromeda_inline_viz', true)
export const [incidentsLog, setIncidentsLog]             = persisted('andromeda_incidents', false)   // P52: opt-in
// Ejecución de archivos y red
export const [fileCreation, setFileCreation]             = persisted('andromeda_file_creation', true)
export const [networkEgress, setNetworkEgress]           = persisted('andromeda_network_egress', true)
// SEC-11: consentimiento para descargar el modelo de embeddings (salida de red) y arranque local de Ollama
export const [embedAutoDownload, setEmbedAutoDownload]   = persisted('andromeda_embed_auto_download', false)
export const [ollamaAutostart, setOllamaAutostart]       = persisted('andromeda_ollama_autostart', true)
// HAR-06: las trazas guardan solo estructura salvo que se encienda esto (texto saneado de secretos)
export const [traceContent, setTraceContent]             = persisted('andromeda_trace_content', false)

// Tema: 'dark' | 'light'  (incógnito es un estado aparte, no un tema)
export const [theme, setTheme]                 = persisted('andromeda_theme', 'dark')

// Visuales
export const [orbsOn, setOrbsOn]               = persisted('andromeda_orbs', true)
// VIS-02: ajuste propio de transparencia (además de prefers-reduced-transparency del sistema)
export const [reduceTransparency, setReduceTransparency] = persisted('andromeda_reduce_transparency', false)
// Fondo animado («Andromeda Field», services/field.js): 'dusk' | 'relief' | 'halftone' | 'fluted' | 'ascii'.
// Clave nueva: todos estrenan el fondo de Andromeda; un id antiguo que llegue por otra vía se traduce (normalizeStyle).
export const [bgStyle, setBgStyle]             = persisted('andromeda_bg_field', 'dusk')

// 1.2 conserva las clases base de 1.1. El modo de color es independiente.
export const DESIGNS = ['1.0', '1.1', '1.2']
export const design = () => '1.2'
try { localStorage.setItem('andromeda_design', JSON.stringify(design())) } catch { /* private */ }
export const designIs = (v) => design() === v
export const designAtLeast = (v) => DESIGNS.indexOf(design()) >= DESIGNS.indexOf(v)
// Clases de <body> para cada diseño (la misma tabla usa el primer pintado del servidor, backend/app/__init__.py)
export const designClasses = (d) => d === '1.0' ? ['design-10'] : d === '1.2' ? ['design-11', 'design-12'] : ['design-11']

// Escala de la interfaz ('auto' o 0.8–1.6) y calidad de render ('auto' | 'high' | 'balanced' | 'low'): ver services/display.js
export const [uiScale, setUiScale]             = persisted('andromeda_ui_scale', 'auto')
export const [renderQuality, setRenderQuality] = persisted('andromeda_render_quality', 'auto')
// Fluidez de las animaciones: 'auto' | '60' | '120' (ver services/motion.js)
export const [fluidity, setFluidity]           = persisted('andromeda_fluidity', 'auto')

// Color de acento del diseño 1.1 (el "azul" del sistema), como en macOS.
// 'andromeda' es el degradado del logo.
export const ACCENTS = [
  // Los 8 acentos de macOS (valores del selector de color de acento del sistema) + el de Andromeda en un tono liso y sobrio
  { id: 'blue',      color: '#0a7cff' },
  { id: 'purple',    color: '#a550a7' },
  { id: 'pink',      color: '#f74f9e' },
  { id: 'red',       color: '#ff5257' },
  { id: 'orange',    color: '#f7821b' },
  { id: 'yellow',    color: '#ffc600' },
  { id: 'green',     color: '#62ba46' },
  { id: 'graphite',  color: '#8c8c8f' },
  { id: 'andromeda', color: '#7a78e6' },
]
export const [accent, setAccent]               = persisted('andromeda_accent', 'andromeda')
// Tema de color: por defecto el degradado de Andromeda (ver services/colorthemes.js). Los ids antiguos
// (los de macOS y 'none') se renombran al cargar; quien no había elegido tema pasa al de Andromeda con sus focos y acento.
export const [colorTheme, setColorTheme]       = persisted('andromeda_color_theme', DEFAULT_COLOR_THEME)
if (theme() === 'macos') { setTheme('dark') }

export const effectiveBgStyle = () => normalizeStyle(bgStyle())
export const [animationsOn, setAnimationsOn]   = persisted('andromeda_animations', true)
// Analíticas: periodo elegido
// Avisos (Ajustes › General). Antes vivían en sessionStorage: en la app de escritorio se olvidaban al cerrar.
export const ALERT_DEFAULTS = { onComplete: true, onVramLow: true, onOllamaDown: true, onError: true, browserNotif: false, sound: false }
export const [alertPrefsRaw, setAlertPrefs] = persisted('andromeda_alert_prefs', ALERT_DEFAULTS)
export const alertPrefs = () => ({ ...ALERT_DEFAULTS, ...alertPrefsRaw() })
export const [metricsRange, setMetricsRange]       = persisted('andromeda_metrics_range', '7d')
// Widgets ocultos por vista: {plantilla: [ids]} (diseño propio de cada cuadro de mando)
export const [metricsHidden, setMetricsHidden] = persisted('andromeda_metrics_hidden', {})
// Umbrales por widget cambiados por el usuario: {id: {warn, bad}} (ver widgets/alerts.js)
export const [metricsThresholds, setMetricsThresholds] = persisted('andromeda_metrics_thresholds', {})
// Chat por voz: auto-envío tras dictar y lectura en voz alta de las respuestas
export const [voiceMode, setVoiceMode]         = persisted('andromeda_voice_mode', false)     // apagado por defecto
export const [ttsVoice, setTtsVoice]           = persisted('andromeda_tts_voice', '')           // '' = la más natural del idioma
export const [ttsRate, setTtsRate]             = persisted('andromeda_tts_rate', 1)
export const [ttsEngine, setTtsEngine]         = persisted('andromeda_tts_engine', 'auto')       // auto = neuronal si hay voz instalada para el idioma; si no, la del sistema
export const [voiceAutoModel, setVoiceAutoModel] = persisted('andromeda_voice_auto_model', true) // baja el modelo de dictado solo
// Sonidos de interfaz: interruptor y volumen (0–1)
export const [soundOn, setSoundOn]             = persisted('andromeda_sound_on', true)
export const [soundVolume, setSoundVolume]     = persisted('andromeda_sound_volume', 0.5)
export const [soundPack, setSoundPack]         = persisted('andromeda_sound_pack', 'glass')
// SND-03/05: nivel de sonido (Apagado · Esenciales · Completo) y «también en segundo plano». Por defecto Esenciales
// (decisión abierta n.º 2 del maestro, resuelta así el 15/11). Quien tenía el sonido apagado sigue en «off».
const _lvl0 = (() => { try { return localStorage.getItem('andromeda_sound_on') === 'false' ? 'off' : 'essentials' } catch { return 'essentials' } })()
export const [soundLevel, setSoundLevel]       = persisted('andromeda_sound_level', _lvl0)
export const [soundBackground, setSoundBackground] = persisted('andromeda_sound_background', false)
export const [syntaxHl, setSyntaxHl]           = persisted('andromeda_syntax_hl', true)
export const [lineNumbers, setLineNumbers]     = persisted('andromeda_line_numbers', true)

// Personalización de orbes de fondo
//   orbPalette: clave de un preset de paletas (ver presets body.orb-* en index.css)
//   orbSpeed:   multiplicador de velocidad (0.4 = lento … 2.0 = rápido). 1 = normal.
//   orbIntensity: opacidad/brillo global de los orbes (0.4 … 1.4)
export const [orbPalette, setOrbPalette]       = persisted('andromeda_orb_palette', 'aurora')
export const [orbSpeed, setOrbSpeed]           = persisted('andromeda_orb_speed', 1)
export const [orbIntensity, setOrbIntensity]   = persisted('andromeda_orb_intensity', 1)
export const [orbSize, setOrbSize]             = persisted('andromeda_orb_size', 1)        // 0.5 … 1.8
// Colores personalizados: 3 hex. Si está activo, anula el preset de paleta.
export const [orbCustom, setOrbCustom]         = persisted('andromeda_orb_custom', true)
export const [orbColors, setOrbColors]         = persisted('andromeda_orb_colors', [...COLOR_THEMES[0].orbs])

/** Migra un tema guardado con un id antiguo. Si venía de «ninguno», adopta también focos y acento de Andromeda. */
export function migrateColorTheme() {
  const cur = colorTheme()
  const next = migrateThemeId(cur)
  if (next === cur) return
  setColorTheme(next)
  const c = COLOR_THEMES.find(x => x.id === next)
  if (cur === 'none' && c) { setOrbCustom(true); setOrbColors([...c.orbs]); setAccent(c.accent) }
}
migrateColorTheme()

export const [hiddenLibraryTypes, saveHiddenLibraryTypes] = persisted('andromeda_library_hidden_types', [])
export const [libraryInfo, saveLibrary] = persisted('andromeda_library_meta', {})
export const [libraryPins, saveLibraryPins] = persisted('andromeda_art_pinned', [])
