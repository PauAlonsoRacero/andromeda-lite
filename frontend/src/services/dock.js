/**
 * dock.js — PANE-01: modelo (puro y probado) del motor de paneles.
 * Un solo contenedor con zona (derecha, abajo, flotante, maximizado), tamaño por zona y pestaña activa. Esta lógica no toca
 * el DOM ni el almacenamiento: `stores/dock.js` la usa y `components/Dock.jsx` la dibuja.
 *
 * ADR (layout propio frente a librería): se evaluaron dockview, golden-layout y rc-dock. Las tres traen su propio sistema de
 * pestañas y árbol de paneles, no encajan con SolidJS (adaptadores propios) y suman 100–300 kB para una necesidad que son
 * cuatro zonas y un contenedor. Se hizo un layout propio de ~150 líneas, sin dependencias. Si algún día hacen falta
 * divisiones anidadas arbitrarias, se reabre. Ver docs/dev/adr-paneles.md.
 */
import { focusInfo } from './keymap.js'

export const ZONES = ['right', 'bottom', 'float', 'max']
export const TABS = ['terminal', 'browser', 'files', 'run']
export const LIMITS = { rightW: [320, 900], bottomH: [160, 700], floatW: [320, 1400], floatH: [200, 1000] }
export const DEFAULTS = Object.freeze({
  open: false, zone: 'right', prev: 'right', tab: 'terminal',
  right: { w: 460 }, bottom: { h: 300 }, float: { x: 96, y: 96, w: 560, h: 380 },
})

const clamp = (v, [lo, hi], fb) => { const n = Number(v); return Number.isFinite(n) ? Math.min(hi, Math.max(lo, Math.round(n))) : fb }

/** Estado válido a partir de cualquier cosa guardada (versiones antiguas, JSON roto, valores locos). */
export function normalize(raw, vw = 1280, vh = 800) {
  const r = raw && typeof raw === 'object' ? raw : {}
  const zone = ZONES.includes(r.zone) ? r.zone : DEFAULTS.zone
  const prev = ZONES.includes(r.prev) && r.prev !== 'max' ? r.prev : 'right'
  const f = r.float || {}
  const w = clamp(f.w, LIMITS.floatW, DEFAULTS.float.w), h = clamp(f.h, LIMITS.floatH, DEFAULTS.float.h)
  return {
    open: !!r.open, zone, prev, tab: TABS.includes(r.tab) ? r.tab : DEFAULTS.tab,
    right: { w: clamp(r.right?.w, LIMITS.rightW, DEFAULTS.right.w) },
    bottom: { h: clamp(r.bottom?.h, LIMITS.bottomH, DEFAULTS.bottom.h) },
    // flotante siempre visible: la esquina no puede quedar fuera de la ventana
    float: { w, h, x: Math.max(0, Math.min(Math.round(Number(f.x)) || DEFAULTS.float.x, Math.max(0, vw - 80))), y: Math.max(0, Math.min(Math.round(Number(f.y)) || DEFAULTS.float.y, Math.max(0, vh - 60))) },
  }
}

export function setZone(s, zone) {
  if (!ZONES.includes(zone)) return s
  return { ...s, zone, prev: zone === 'max' ? s.prev : zone }
}
/** Maximizar / restaurar: vuelve a la zona de antes. */
export function toggleMax(s) {
  return s.zone === 'max' ? { ...s, zone: s.prev || 'right' } : { ...s, prev: s.zone, zone: 'max' }
}
export function resize(s, zone, dx = 0, dy = 0) {
  if (zone === 'right') return { ...s, right: { w: clamp(s.right.w - dx, LIMITS.rightW, s.right.w) } }       // el borde izquierdo: arrastrar a la izquierda ensancha
  if (zone === 'bottom') return { ...s, bottom: { h: clamp(s.bottom.h - dy, LIMITS.bottomH, s.bottom.h) } }
  if (zone === 'float') return { ...s, float: { ...s.float, w: clamp(s.float.w + dx, LIMITS.floatW, s.float.w), h: clamp(s.float.h + dy, LIMITS.floatH, s.float.h) } }
  return s
}
export function moveFloat(s, dx, dy, vw = 1280, vh = 800) {
  return { ...s, float: { ...s.float, x: Math.max(0, Math.min(s.float.x + dx, vw - 80)), y: Math.max(0, Math.min(s.float.y + dy, vh - 60)) } }
}

/** Atajos (PMN-018): Primary+` abre/cierra el panel y Primary+Mayús+M lo maximiza (Primary = ⌘ en macOS, Ctrl en Windows/Linux; el
 * otro modificador ya no vale). Con el foco en un terminal NO se interceptan (Ctrl+` es del propio terminal). null si no es de este módulo. */
export function keyAction(e, platform) {
  if (e.altKey || (e.target && focusInfo(e.target).scope === 'terminal')) return null
  const mod = platform ? (platform === 'mac' ? e.metaKey && !e.ctrlKey : e.ctrlKey && !e.metaKey) : (e.ctrlKey || e.metaKey)
  if (!mod) return null
  if (!e.shiftKey && (e.key === '`' || e.code === 'Backquote')) return 'toggle'
  if (e.shiftKey && (e.key === 'M' || e.key === 'm')) return 'max'
  return null
}

/** Estilo (variables CSS) que ocupa el panel acoplado en el área principal: el chat reserva ese espacio, no lo tapa. */
export function reserve(s) {
  if (!s.open) return { right: 0, bottom: 0 }
  return { right: s.zone === 'right' ? s.right.w : 0, bottom: s.zone === 'bottom' ? s.bottom.h : 0 }
}

/** Dirección de la ventana externa: SIEMPRE el mismo origen que la app (nunca otro), con pestaña y terminal validadas. */
export function externalUrl(origin, tab, term) {
  let u
  try { u = new URL(origin) } catch { return null }
  if (!['http:', 'https:'].includes(u.protocol)) return null
  const q = new URLSearchParams()
  q.set('dock', TABS.includes(tab) ? tab : 'terminal')
  if (typeof term === 'string' && /^[0-9a-f]{12}$/.test(term)) q.set('term', term)
  return `${u.origin}/?${q.toString()}`
}
