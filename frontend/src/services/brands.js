/**
 * brands.js — UI-01: logos de conectores y CLI, empaquetados en local (frontend/src/data/brands.json, generado
 * por scripts/gen_brand_icons.py desde simple-icons, CC0). Nunca se pide un logo a la red.
 * Sin logo → monograma con la inicial (y, si hay, la segunda palabra), para que todas las tarjetas tengan icono.
 */
import data from '../data/brands.json' with { type: 'json' }

export const VIEWBOX = data.viewBox || '0 0 24 24'

export function brandPath(id) {
  const e = data.icons[String(id || '')]
  return e ? e.d : null
}

export function hasBrand(id) { return brandPath(id) !== null }

export function monogram(name) {
  const w = String(name || '?').replace(/[^\p{L}\p{N} ]/gu, ' ').trim().split(/\s+/).filter(Boolean)
  if (!w.length) return '?'
  return (w.length > 1 ? w[0][0] + w[1][0] : w[0].slice(0, 2)).toUpperCase().slice(0, 2)
}

/** Estado visible de un conector MCP: 'on' conectado, 'action' necesita algo del usuario, 'error', 'off'. */
export function connState(s) {
  if (!s || !s.enabled) return 'off'
  if (s.connected) return 'on'
  if (s.status === 'error') return 'error'
  return 'action'
}
