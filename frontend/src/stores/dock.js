/**
 * dock.js (store) — PANE-01: estado del contenedor de paneles. Persiste en /api/uistate/dock (disco) con copia en localStorage.
 * Las pestañas disponibles son SOLO las funciones que existen (registerDockTab): un icono no aparece si no hay función detrás.
 */
import { createSignal } from 'solid-js'
import { normalize, setZone as zSet, toggleMax as zMax, resize as zResize, moveFloat as zMove, TABS } from '../services/dock.js'

const KEY = 'andromeda_dock'
const vp = () => [typeof window !== 'undefined' ? window.innerWidth : 1280, typeof window !== 'undefined' ? window.innerHeight : 800]
const readLocal = () => { try { return JSON.parse(localStorage.getItem(KEY) || 'null') } catch { return null } }

export const [dock, setDockSignal] = createSignal(normalize(readLocal(), ...vp()))
export const [dockTabs, setDockTabs] = createSignal([])   // [{id,title}] solo de funciones que existen
export const [dockInfo, setDockInfo] = createSignal({ known: false, supported: true, sandbox: 'none', detail: '' })

let saveTimer = null
function persist(s) {
  try { localStorage.setItem(KEY, JSON.stringify(s)) } catch { /* sin almacenamiento */ }
  clearTimeout(saveTimer)
  saveTimer = setTimeout(() => {
    fetch('/api/uistate/dock', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ value: s }) }).catch(() => {})
  }, 400)
}
const apply = (fn) => { const next = normalize(fn(dock()), ...vp()); setDockSignal(next); persist(next) }

/** Cada función (terminal, navegador, archivos) se registra una vez; el orden de TABS manda. */
export function registerDockTab(tab) {
  if (!TABS.includes(tab.id)) return
  setDockTabs(cur => cur.some(x => x.id === tab.id) ? cur : [...cur, tab].sort((a, b) => TABS.indexOf(a.id) - TABS.indexOf(b.id)))
}

/** Qué funciones existen de verdad: el terminal solo si el servidor lo soporta (no en Windows aún); navegador y archivos siempre. */
let capsInFlight = null
export function refreshDockCapabilities() {
  if (capsInFlight) return capsInFlight
  capsInFlight = (async () => {
    let supported = true
    try {
      const r = await fetch('/api/code/terminals')
      if (r.ok) { const d = await r.json(); supported = d.supported !== false; setDockInfo({ known: true, supported, sandbox: d.sandbox || 'none', detail: d.sandbox_detail || '' }) }
    } catch { /* sin backend: se asume lo habitual */ }
    const tabs = [{ id: 'browser', title: 'pane.tab_browser' }, { id: 'files', title: 'pane.tab_files' }, { id: 'run', title: 'pane.tab_run' }]
    if (supported) tabs.unshift({ id: 'terminal', title: 'pane.tab_terminal' })
    setDockTabs(tabs)                       // una sola asignación: sin estados intermedios vacíos que relancen a quien lo observa
  })().finally(() => { capsInFlight = null })
  return capsInFlight
}

export async function hydrateDock() {
  try {
    const r = await fetch('/api/uistate/dock')
    const v = r.ok ? (await r.json())?.value : null
    if (v) setDockSignal(normalize(v, ...vp()))
  } catch { /* se queda con la copia local */ }
}

export const openDock = (tab) => apply(s => ({ ...s, open: true, tab: tab || s.tab }))
export const closeDock = () => apply(s => ({ ...s, open: false }))
export const toggleDock = () => apply(s => ({ ...s, open: !s.open }))
export const setDockTab = (tab) => apply(s => ({ ...s, tab }))
export const setDockZone = (z) => apply(s => zSet(s, z))
export const toggleDockMax = () => apply(s => zMax(s))
export const resizeDock = (zone, dx, dy) => apply(s => zResize(s, zone, dx, dy))
export const moveDock = (dx, dy) => apply(s => { const [w, h] = vp(); return zMove(s, dx, dy, w, h) })
