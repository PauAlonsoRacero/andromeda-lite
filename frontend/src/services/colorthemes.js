/**
 * colorthemes.js — Temas de color propios (el predeterminado es el degradado de Andromeda). Cada tema aporta:
 *   · orbs     los tres focos del fondo
 *   · accent   id de ACCENTS (acento del 1.1)
 *   · h, s     matiz y saturación base del tinte de superficies, en claro y oscuro
 *   · neutral  (opcional) gris puro estilo macOS: sin tinte extra en claro y superficies oscuras algo más claras (grafito, no negro)
 * themeVars() devuelve las variables CSS a poner en <body>; es pura y se prueba sin DOM.
 */
export const DEFAULT_COLOR_THEME = 'andromeda'
export const COLOR_THEMES = [
  // El de la marca: el degradado coral → violeta → azul del logo. Es el tema por defecto.
  { id: 'andromeda', orbs: ['#f0795f', '#c87bd8', '#5b78f5'], accent: 'andromeda', h: 248, s: 24 },
  { id: 'emerald',   orbs: ['#2fb68a', '#3a7ca5', '#9bd36a'], accent: 'green',     h: 168, s: 22 },
  { id: 'amber',     orbs: ['#e9a23b', '#b0508f', '#6a5acd'], accent: 'orange',    h: 28,  s: 20 },
  { id: 'coral',     orbs: ['#ff7a59', '#ff4f8b', '#ffb347'], accent: 'pink',      h: 350, s: 22 },
  { id: 'violet',    orbs: ['#8e5cf5', '#e0489e', '#4f7df0'], accent: 'purple',    h: 275, s: 24 },
  { id: 'sapphire',  orbs: ['#4d8dff', '#ff6fa8', '#7b5cff'], accent: 'blue',      h: 228, s: 26 },
  { id: 'lagoon',    orbs: ['#2bb3d9', '#2d6cdf', '#4fd6b5'], accent: 'blue',      h: 200, s: 26 },
  { id: 'dune',      orbs: ['#d98a3d', '#8c4f2a', '#e8c06a'], accent: 'yellow',    h: 32,  s: 16 },
  { id: 'glacier',   orbs: ['#7fd0ff', '#5b8def', '#b5e6f7'], accent: 'graphite',  h: 210, s: 20 },
  // Gris de macOS (Grafito): superficies neutras, focos plateados y acento grafito
  { id: 'graphite',  orbs: ['#a1a1aa', '#71717a', '#d4d4d8'], accent: 'graphite',  h: 240, s: 3, neutral: true },
  // Plano: sin degradado ni focos; superficies lisas de gris neutro, como macOS «normal» (acento azul del sistema).
  // `flat` apaga el fondo animado; el cristal conserva su desenfoque (translúcido, sin tinte) (ver ui12.css · body.theme-flat).
  { id: 'plain',     orbs: ['#a1a1aa', '#71717a', '#d4d4d8'], accent: 'blue',      h: 0,   s: 0, neutral: true, flat: true },
]
/** Nombres antiguos (los de macOS) y 'none' → id actual. Se aplica una vez al cargar los ajustes guardados. */
export const LEGACY_THEME_IDS = {
  none: 'andromeda', sequoia: 'emerald', sonoma: 'amber', ventura: 'coral', monterey: 'violet',
  bigsur: 'sapphire', catalina: 'lagoon', mojave: 'dune', tahoe: 'glacier',
}
export const migrateThemeId = (id) => LEGACY_THEME_IDS[id] || id
export const COLOR_THEME_IDS = COLOR_THEMES.map(c => c.id)
/** ¿El tema es «plano» (sin degradado ni focos)? */
export const isFlatTheme = (id) => !!COLOR_THEMES.find(c => c.id === id)?.flat

const hsl = (h, s, l, a) => a == null ? `hsl(${h} ${s}% ${l}%)` : `hsl(${h} ${s}% ${l}% / ${a})`

/** Superficies lisas de gris neutro (sin tinte). Referencia: la escala de grises de macOS, aproximada (no son valores oficiales). */
function flatVars(mode) {
  if (mode === 'light') return {
    '--bg-0': hsl(0, 0, 92.5), '--bg-1': hsl(0, 0, 96.5), '--bg-2': '#ffffff',
    '--glass': hsl(0, 0, 100, 0.76), '--glass-bright': hsl(0, 0, 100, 0.88),
    '--titlebar-bg': hsl(0, 0, 92.5, 1), '--sidebar-bg': hsl(0, 0, 90, 1),
  }
  return {
    '--bg-0': hsl(0, 0, 11.5), '--bg-1': hsl(0, 0, 14), '--bg-2': hsl(0, 0, 18),
    '--glass': hsl(0, 0, 20, 0.72), '--glass-bright': hsl(0, 0, 23, 0.84),
    '--titlebar-bg': hsl(0, 0, 11.5, 1), '--sidebar-bg': hsl(0, 0, 16.5, 1),
  }
}

/** Variables CSS del tinte para un tema y un modo ('dark' | 'light'). {} si el id no existe. */
export function themeVars(id, mode) {
  const c = COLOR_THEMES.find(x => x.id === id)
  if (!c) return {}
  if (c.flat) return flatVars(mode)
  const { h, s } = c
  if (mode === 'light') {
    const k = c.neutral ? 0 : 8                       // el gris puro no sube la saturación en claro
    const g = c.neutral ? 0 : 20
    return {
      '--bg-0': hsl(h, s + k, c.neutral ? 91 : 93), '--bg-1': hsl(h, s + (c.neutral ? 0 : 6), c.neutral ? 95 : 96), '--bg-2': '#ffffff',
      '--glass': hsl(h, s + g, c.neutral ? 98 : 99, 0.55), '--glass-bright': hsl(h, s + g, c.neutral ? 98 : 99, 0.78),
      '--titlebar-bg': hsl(h, s + (c.neutral ? 0 : 10), c.neutral ? 93 : 95, 0.92), '--sidebar-bg': hsl(h, s + (c.neutral ? 0 : 4), c.neutral ? 86 : 88, 0.92),
    }
  }
  const L = c.neutral ? 5 : 0                         // grafito: superficies oscuras un poco más claras (como macOS), no negro
  return {
    '--bg-0': hsl(h, s, 6 + L), '--bg-1': hsl(h, s, 9 + L), '--bg-2': hsl(h, s, 13 + L),
    '--glass': hsl(h, s, 14 + L, 0.62), '--glass-bright': hsl(h, s, 20 + L, 0.74),
    '--titlebar-bg': hsl(h, s, 6 + L, 0.9), '--sidebar-bg': hsl(h, s, 8 + L, 0.82),
  }
}

export const THEME_VAR_NAMES = ['--bg-0', '--bg-1', '--bg-2', '--glass', '--glass-bright', '--titlebar-bg', '--sidebar-bg']

/** Aplica (o quita, con id 'none') el tinte sobre un elemento con .style. */
export function applyThemeVars(el, id, mode) {
  const vars = themeVars(id, mode)
  for (const n of THEME_VAR_NAMES) {
    if (vars[n]) el.style.setProperty(n, vars[n]); else el.style.removeProperty(n)
  }
}
