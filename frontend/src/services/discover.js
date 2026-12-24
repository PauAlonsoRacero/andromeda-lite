// services/discover.js — UX-004: lógica pura de «Descubrir» (contexto para «Para ti», rutas profundas y textos de sección).
// Sin dependencias de Solid: se prueba con node --test.

export const SECTIONS = ['for-you', 'new', 'popular']

// Texto de los últimos N mensajes del usuario (solo locales) para que el servidor elija «Para ti». En incógnito, nada.
export function recentContext(messages, { n = 6, incognito = false, max = 2000 } = {}) {
  if (incognito || !Array.isArray(messages)) return ''
  const txt = messages.filter(m => m && m.role === 'user' && typeof m.content === 'string')
    .slice(-n).map(m => m.content).join('\n')
  return txt.slice(-max)
}

// Ruta profunda ↔ vista. '#/customize/skills/section/new', '#/customize/plugins/category/security'
export function parseRoute(hash) {
  const m = /^#\/customize\/(skills|plugins)(?:\/(section|category)\/([a-z0-9-]+))?\/?$/.exec(String(hash || ''))
  if (!m) return null
  const view = !m[2] ? { type: 'home' } : (m[2] === 'section' ? { type: 'section', id: m[3] } : { type: 'category', id: m[3] })
  if (view.type === 'section' && !SECTIONS.includes(view.id)) return null
  return { kind: m[1], view }
}

export function formatRoute(kind, view) {
  const base = `#/customize/${kind === 'plugins' ? 'plugins' : 'skills'}`
  if (!view || view.type === 'home') return base
  return `${base}/${view.type}/${encodeURIComponent(view.id)}`
}

// Clave i18n del título de cada sección. «popular» sin contadores reales = «Destacadas».
export function sectionKey(id, popularLabel = 'featured') {
  if (id === 'for-you') return 'ux.discover.for_you'
  if (id === 'new') return 'ux.discover.new'
  return popularLabel === 'featured' ? 'ux.discover.featured' : 'ux.discover.popular'
}

export function listParams({ kind, view, q = '', sort = 'name', page = 1, context = '', incognito = false }) {
  const p = { kind, q, sort, page }
  if (view?.type === 'section') { p.section = view.id; p.context = incognito ? '' : context; p.incognito = !!incognito }
  if (view?.type === 'category') p.category = view.id
  return p
}
