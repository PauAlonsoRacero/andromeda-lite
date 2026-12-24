/** recap.js — Lógica pura de «Tu resumen» (sin DOM). */
export const RECAP_RANGES = ['7d', '30d', '365d']

/** Alturas 0–100 para barras; un valor 0 no deja barra y el máximo ocupa el 100 %. */
export function scaleBars(values) {
  const arr = Array.isArray(values) ? values.map(v => (Number.isFinite(v) && v > 0 ? v : 0)) : []
  const max = Math.max(0, ...arr)
  return arr.map(v => (max === 0 ? 0 : Math.max(v > 0 ? 4 : 0, Math.round((v / max) * 100))))
}

/** Hora con más mensajes tuyos, o null si no hay datos. */
export function peakHour(perHour) {
  if (!Array.isArray(perHour)) return null
  let best = -1, at = null
  perHour.forEach((v, h) => { if (v > best && v > 0) { best = v; at = h } })
  return at
}

export const hh = (h) => String(h).padStart(2, '0') + ':00'
export const isEmptyRecap = (r) => !r || ((r.messages?.user || 0) + (r.messages?.assistant || 0)) === 0
