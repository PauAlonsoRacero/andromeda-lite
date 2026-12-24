import { t as t17 } from './../stores/i18n.js'
/**
 * TitleBar.jsx — Barra de título custom para la app de escritorio (frameless).
 * Solo se muestra dentro de pywebview. Es parte del DOM: hereda el tema
 * (incluido el modo incógnito) automáticamente.
 */
import { createSignal, onMount, onCleanup, Show } from 'solid-js'
import { Portal } from 'solid-js/web'
import { t } from '../stores/i18n.js'
import { playSound } from '../services/sound.js'
import { clientLog } from '../services/clientlog.js'
import { registry as commandRegistry } from '../services/commands.js'

export default function TitleBar() {
  const [isDesktop, setIsDesktop] = createSignal(!!window.pywebview)
  // UX-003: en macOS la ventana lleva los semáforos NATIVOS (barra de título transparente, desktop.py); entonces no se
  // pinta la isla propia (antes salían duplicados). Si el escritorio no los pudo activar, la isla sigue como respaldo.
  const [nativeCtl, setNativeCtl] = createSignal(false)
  const askNative = () => {
    const p = window.pywebview?.api?.native_controls?.()
    if (p && typeof p.then === 'function') p.then((v) => setNativeCtl(!!v)).catch((e) => report('native_controls', e))
  }

  onMount(() => {
    const listeners = new AbortController()
    const { signal } = listeners
    let readyTimer
    // pywebview inyecta su API un instante después de cargar
    if (!window.pywebview) {
      readyTimer = setTimeout(() => { setIsDesktop(!!window.pywebview); askNative() }, 600)
      window.addEventListener('pywebviewready', () => { setIsDesktop(true); clearTimeout(readyTimer); askNative() }, { once: true, signal })
    } else askNative()
    const nativeTimer = setTimeout(askNative, 1500)                    // los semáforos se activan al mostrarse la ventana
    window.addEventListener('andromeda-native-controls', (e) => setNativeCtl(!!e.detail), { signal })   // aviso directo de desktop.py
    // PMN-019: el menú nativo (desktop.py `invoke_command`) llega como `command_id`; se ejecuta por el MISMO registro que
    // teclado y paleta (una sola vía). Id desconocido o deshabilitado → no hace nada; nunca se evalúa texto recibido.
    window.addEventListener('andromeda-command', (e) => {
      const id = typeof e.detail === 'string' ? e.detail : ''
      if (id) commandRegistry.execute(id, {}, 'menu')
    }, { signal })
    onCleanup(() => {
      listeners.abort()
      clearTimeout(readyTimer)
      clearTimeout(nativeTimer)
    })
  })

  const api = () => window.pywebview?.api
  const isMac = /Mac/i.test(navigator.platform || navigator.userAgent)

  // Las llamadas a pywebview devuelven Promises; si una se rechaza (excepción
  // en Python) y no la capturamos, algunas builds dejan de procesar clics
  // siguientes. Capturamos siempre.
  const SOUND_OF = { close: 'close' }          // SND-04: minimizar/maximizar no suenan (mapa B.3)
  // UX-003: sin retardo al cerrar (antes 320 ms para dejar sonar el acorde); el sonido se lanza sin bloquear. Los errores
  // de la API ya no se tragan: se registran (siguen capturados para no dejar la ventana sin responder a más clics).
  const report = (fn, e) => { try { clientLog('ventana · ' + fn + ' falló', String(e?.message || e || ''), {}, 'warn') } catch { /* sin registro */ } }
  const call = (fn) => {
    if (SOUND_OF[fn]) { try { playSound(SOUND_OF[fn]) } catch { /* el sonido nunca bloquea */ } }
    try {
      const p = api()?.[fn]?.()
      if (p && typeof p.catch === 'function') p.catch((e) => report(fn, e))
    } catch (e) { report(fn, e) }
  }

  return (
    <Show when={isDesktop()}>
      <div class="titlebar">
        <Show when={isMac}>
          {/* Hueco del mismo ancho: ahí van los semáforos nativos o, de respaldo, la isla de abajo. */}
          <div class="titlebar-traffic-spacer" aria-hidden="true" />
        </Show>
        <Show when={isMac && !nativeCtl()}>
          {/* Isla de botones de ventana, pintada en <body> POR ENCIMA de cualquier
              capa. Antes Configuración o Sistema la cubrían y difuminaban, y no
              se podía cerrar, minimizar ni ampliar la ventana. */}
          <Portal>
            <div class="tl-island" role="toolbar" aria-label={t17('titlebar.window_ui')}>
              <button class="tl tl-close" title={t('title.close')} onClick={() => call('close')} />
              <button class="tl tl-min" title={t('title.minimize')} onClick={() => call('minimize')} />
              <button class="tl tl-max" title={t('title.maximize')} onClick={() => call('toggle_maximize')} />
            </div>
          </Portal>
        </Show>
        <div class="titlebar-drag pywebview-drag-region">
          {/* macOS 26/27: junto a los semáforos nativos no va el nombre de la app (como Claude, Finder o Notas) */}
          <Show when={!(isMac && nativeCtl())}>
            <img src="/andromeda-logo.png" alt="" style="width:16px;height:16px;object-fit:contain;opacity:0.8" />
            <span class="titlebar-name">Andromeda</span>
          </Show>
        </div>
        <Show when={!isMac}><Portal><div class="titlebar-controls tl-island-right">
          <button class="tb-btn" title={t('title.minimize')} onClick={() => call('minimize')}>
            <svg width="11" height="11" viewBox="0 0 11 11"><line x1="1" y1="5.5" x2="10" y2="5.5" stroke="currentColor" stroke-width="1.1"/></svg>
          </button>
          <button class="tb-btn" title={t('title.maximize')} onClick={() => call('toggle_maximize')}>
            <svg width="11" height="11" viewBox="0 0 11 11"><rect x="1.5" y="1.5" width="8" height="8" rx="1" fill="none" stroke="currentColor" stroke-width="1.1"/></svg>
          </button>
          <button class="tb-btn tb-close" title={t('title.close')} onClick={() => call('close')}>
            <svg width="11" height="11" viewBox="0 0 11 11"><path d="M1.5 1.5 L9.5 9.5 M9.5 1.5 L1.5 9.5" stroke="currentColor" stroke-width="1.1"/></svg>
          </button>
        </div></Portal><div class="titlebar-controls-spacer" aria-hidden="true" /></Show>
      </div>
    </Show>
  )
}
