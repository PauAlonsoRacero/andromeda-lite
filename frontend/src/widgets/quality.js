/**
 * quality.js — Lógica pura del panel de calidad percibida (MLOps fase 4). Sin DOM.
 * Regla de honestidad: con menos de `min` votos NO se da una nota, solo el recuento y el intervalo.
 */

/** Posición de la barra de intervalo (en % del eje 0..100) y del punto. null si no hay datos. */
export function ciBar(rate, ci) {
  if (rate == null || !ci) return null
  const lo = Math.min(100, Math.max(0, ci[0])), hi = Math.min(100, Math.max(0, ci[1]))
  return { left: lo, width: Math.max(1, hi - lo), point: Math.min(100, Math.max(0, rate)) }
}

/** 'none' sin votos suficientes; si no, por el LÍMITE INFERIOR del intervalo (prudente). */
export function qualityState(s) {
  if (!s || !s.enough || !s.ci) return 'none'
  return s.ci[0] >= 80 ? 'ok' : s.ci[0] >= 60 ? 'warn' : 'bad'
}

/** Cuántos votos faltan para poder dar una nota. */
export function missing(s, min) {
  return Math.max(0, (min || 30) - (s?.n || 0))
}

export function formatCi(s) {
  if (!s || s.rate == null) return '—'
  return s.ci ? `${s.rate} % (${s.ci[0]}–${s.ci[1]} %)` : `${s.rate} %`
}
