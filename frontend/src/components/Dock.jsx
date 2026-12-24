/**
 * Dock.jsx — PANE-01: contenedor único de paneles (terminal, navegador, archivos).
 * Zonas: derecha, abajo, flotante, maximizado y ventana externa. El panel acoplado RESERVA su espacio en <main>
 * (padding por variables CSS), así que el chat no se reorganiza debajo de él. Estado persistido (stores/dock.js).
 */
import { tp } from '../services/pmnText.js'
import { For, Show, Switch, Match, createEffect, lazy, onCleanup, onMount } from 'solid-js'
import { dock, dockTabs, closeDock, setDockTab, setDockZone, toggleDockMax, resizeDock, moveDock, toggleDock, hydrateDock, refreshDockCapabilities } from '../stores/dock.js'
import { keyAction, externalUrl } from '../services/dock.js'
import { detectPlatform } from '../services/keymap.js'
import { t } from '../stores/i18n.js'

const TerminalPanel = lazy(() => import('./TerminalPanel.jsx'))
const BrowserPanel = lazy(() => import('./BrowserPanel.jsx'))
const FilesPanel = lazy(() => import('./FilesPanel.jsx'))
const RunPanel = lazy(() => import('./RunPanel.jsx'))

export function popOut(tab, term) {
  const url = externalUrl(location.origin, tab, term)
  if (!url) return false
  const api = typeof window !== 'undefined' ? window.pywebview?.api : null
  if (api?.open_dock) { api.open_dock(tab, term || '').catch?.(() => {}); return true }   // escritorio: ventana nativa, mismo origen y mismo token
  return !!window.open(url, 'andromeda-dock-' + tab, 'popup,width=900,height=600,noopener=no')
}

export default function Dock(props) {
  onMount(() => {
    refreshDockCapabilities()
    hydrateDock()
    const k = (e) => {
      const a = keyAction(e, detectPlatform())
      if (a === 'toggle') { e.preventDefault(); toggleDock() }
      else if (a === 'max' && dock().open) { e.preventDefault(); toggleDockMax() }
    }
    window.addEventListener('keydown', k)
    onCleanup(() => window.removeEventListener('keydown', k))
  })
  // El área principal reserva el espacio del panel acoplado.
  createEffect(() => {
    const host = props.host?.()
    if (!host) return
    const s = dock()
    host.style.setProperty('--dock-r', (s.open && s.zone === 'right' ? s.right.w : 0) + 'px')
    host.style.setProperty('--dock-b', (s.open && s.zone === 'bottom' ? s.bottom.h : 0) + 'px')
  })
  onCleanup(() => { const h = props.host?.(); h?.style.removeProperty('--dock-r'); h?.style.removeProperty('--dock-b') })

  function drag(kind) {
    return (e) => {
      e.preventDefault()
      let lx = e.clientX, ly = e.clientY
      const mv = (ev) => {
        const dx = ev.clientX - lx, dy = ev.clientY - ly; lx = ev.clientX; ly = ev.clientY
        if (kind === 'move') moveDock(dx, dy); else resizeDock(kind, dx, dy)
      }
      const up = () => { window.removeEventListener('pointermove', mv); window.removeEventListener('pointerup', up) }
      window.addEventListener('pointermove', mv); window.addEventListener('pointerup', up)
    }
  }
  const keyResize = (zone) => (e) => {
    const step = e.shiftKey ? 48 : 16
    const map = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] }
    const d = map[e.key]; if (!d) return
    e.preventDefault(); resizeDock(zone, ...d)
  }
  const z = () => dock().zone
  const style = () => {
    const s = dock()
    if (s.zone === 'float') return { left: s.float.x + 'px', top: s.float.y + 'px', width: s.float.w + 'px', height: s.float.h + 'px' }
    return {}
  }
  return (
    <Show when={dock().open}>
      <section class="dock" classList={{ 'dock-right': z() === 'right', 'dock-bottom': z() === 'bottom', 'dock-float': z() === 'float', 'dock-max': z() === 'max' }}
        style={{ ...style(), '--dock-w': dock().right.w + 'px', '--dock-h': dock().bottom.h + 'px' }} aria-label={t('pane.dock')} data-zone={z()}>
        <Show when={z() === 'right'}><div class="dock-grip dock-grip-l" role="separator" aria-orientation="vertical" tabindex="0" aria-label={t('pane.resize')} onPointerDown={drag('right')} onKeyDown={keyResize('right')} /></Show>
        <Show when={z() === 'bottom'}><div class="dock-grip dock-grip-t" role="separator" aria-orientation="horizontal" tabindex="0" aria-label={t('pane.resize')} onPointerDown={drag('bottom')} onKeyDown={keyResize('bottom')} /></Show>
        <header class="dock-head" onPointerDown={z() === 'float' ? (e) => { if (e.target === e.currentTarget) drag('move')(e) } : undefined}>
          <div class="dock-tabs" role="tablist" aria-label={tp('pmn.tabs_dock')}>
            <For each={dockTabs()}>{(x) => (
              <button role="tab" aria-controls="dock-body" id={`dock-body-tab-${encodeURIComponent(x.id)}`} class="dock-tab" classList={{ on: dock().tab === x.id }} tabindex={dock().tab === x.id ? 0 : -1} aria-selected={dock().tab === x.id} onClick={() => setDockTab(x.id)}>{t(x.title)}</button>
            )}</For>
          </div>
          <div class="dock-acts">
            <button class="dock-btn" classList={{ on: z() === 'right' }} aria-label={t('pane.to_right')} title={t('pane.to_right')} onClick={() => setDockZone('right')}>▕</button>
            <button class="dock-btn" classList={{ on: z() === 'bottom' }} aria-label={t('pane.to_bottom')} title={t('pane.to_bottom')} onClick={() => setDockZone('bottom')}>▁</button>
            <button class="dock-btn" classList={{ on: z() === 'float' }} aria-label={t('pane.to_float')} title={t('pane.to_float')} onClick={() => setDockZone('float')}>◱</button>
            <button class="dock-btn" classList={{ on: z() === 'max' }} aria-label={z() === 'max' ? t('pane.restore') : t('pane.maximize')} title={z() === 'max' ? t('pane.restore') : t('pane.maximize')} onClick={toggleDockMax}>{z() === 'max' ? '❐' : '□'}</button>
            <button class="dock-btn" aria-label={t('pane.pop_out')} title={t('pane.pop_out')} onClick={() => { if (popOut(dock().tab)) closeDock() }}>↗</button>
            <button class="dock-btn" aria-label={t('pane.close')} title={t('pane.close')} onClick={closeDock}>×</button>
          </div>
        </header>
        <div class="dock-body" role="tabpanel" id="dock-body" aria-labelledby={`dock-body-tab-${encodeURIComponent(dock().tab)}`}>
          <Switch>
            <Match when={dock().tab === 'terminal'}><TerminalPanel /></Match>
            <Match when={dock().tab === 'browser'}><BrowserPanel /></Match>
            <Match when={dock().tab === 'files'}><FilesPanel /></Match>
            <Match when={dock().tab === 'run'}><div class="run-host"><RunPanel /></div></Match>
          </Switch>
        </div>
        <Show when={z() === 'float'}><div class="dock-grip dock-grip-br" aria-label={t('pane.resize')} onPointerDown={drag('float')} /></Show>
      </section>
    </Show>
  )
}
