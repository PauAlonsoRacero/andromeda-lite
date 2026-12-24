/**
 * chatSteps.js — UI7-STEPS (19-dic). Pasos visibles de una respuesta normal del chat, como en Claude o Perplexity:
 * «Pensando» → «Buscando en internet» → «Leyendo 3 fuentes» → «Escribiendo». Antes solo había una frase que se sustituía
 * y, al terminar, no quedaba rastro. Cada fase real del servidor abre un paso y cierra el anterior; al terminar se guarda un resumen
 * plegable («Buscó en internet, leyó 3 fuentes · 6 s ›»). Puro (probado con node --test).
 */
export const PHASES = ['queued', 'thinking', 'searching', 'reading', 'memory', 'documents', 'writing']

/** Añade (o actualiza) un paso. `now` inyectable. Fases repetidas seguidas solo cambian la etiqueta del paso en curso. */
export function pushStep(steps, { phase, label, detail = null }, now = Date.now()) {
  const list = (steps || []).map(s => ({ ...s }))
  const last = list[list.length - 1]
  if (last && last.phase === phase) {
    if (label && label !== last.label) last.label = label
    if (detail != null) last.detail = detail
    return list
  }
  if (last && last.t1 == null) last.t1 = now
  // «queued» y «thinking» seguidos son el mismo paso de espera
  if (last && last.phase === 'queued' && phase === 'thinking') { last.phase = 'thinking'; last.label = label; last.t1 = null; return list }
  list.push({ phase, label: label || '', detail, t0: now, t1: null })
  return list.slice(-12)
}

/** Cierra el paso en curso (al terminar la respuesta). */
export function closeSteps(steps, now = Date.now()) {
  return (steps || []).map((s, i, a) => (i === a.length - 1 && s.t1 == null ? { ...s, t1: now } : s))
}

export const totalMs = (steps) => {
  if (!steps?.length) return 0
  const a = steps[0].t0, b = steps[steps.length - 1].t1 ?? steps[steps.length - 1].t0
  return Math.max(0, b - a)
}

export function fmtSecs(ms) {
  const s = ms / 1000
  return s < 10 ? `${s.toFixed(1).replace('.0', '')} s` : s < 60 ? `${Math.round(s)} s` : `${Math.floor(s / 60)} min ${Math.round(s % 60)} s`
}

/** ¿Merece la pena enseñar el resumen al terminar? Solo si hubo algo más que pensar y escribir (búsqueda, lectura, memoria…). */
export function worthSummary(steps, meta = {}) {
  return (steps || []).some(s => !['queued', 'thinking', 'writing'].includes(s.phase)) || !!(meta?.web_sources?.length || meta?.rag_sources?.length)
}

/** Resumen de una línea en el idioma activo. `t` = traductor. */
export function summaryText(steps, meta, t) {
  const out = []
  const has = (p) => (steps || []).some(s => s.phase === p)
  if (has('searching') || meta?.web_search) out.push(t('ui7.st_searched'))
  const nWeb = meta?.web_sources?.length || 0
  if (nWeb) out.push(t(nWeb === 1 ? 'ui7.st_read_one' : 'ui7.st_read_n').replace('{n}', nWeb))
  const nDocs = meta?.rag_sources?.length || 0
  if (nDocs) out.push(t(nDocs === 1 ? 'ui7.st_docs_one' : 'ui7.st_docs_n').replace('{n}', nDocs))
  if (meta?.memories_used) out.push(t('ui7.st_memory'))
  if (!out.length) out.push(t('ui7.st_thought'))
  const s = out.join(', ')
  return s.charAt(0).toUpperCase() + s.slice(1)
}

/** Dominio legible de una fuente web. */
export function domainOf(url) {
  try { return new URL(url).hostname.replace(/^www\./, '') } catch { return String(url || '') }
}
