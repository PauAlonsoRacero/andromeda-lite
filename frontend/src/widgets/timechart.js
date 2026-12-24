/** timechart.js — Cálculos de los gráficos de tiempo de Analíticas. Lógica pura, sin DOM. */

/** Tope del eje: el siguiente número redondo (1, 2, 5 × 10ⁿ), para que la etiqueta se lea de un vistazo. */
export function niceMax(v) {
  if (!(v > 0)) return 1
  const p = 10 ** Math.floor(Math.log10(v))
  for (const k of [1, 2, 3, 4, 5, 6, 8, 10]) if (v <= k * p * 1.0000001) return Number((k * p).toPrecision(2))
  return v
}

/** Índice de la posición más cercana a `x`; null sin puntos. */
export function nearestIndex(x, xs) {
  if (!xs.length) return null
  let best = 0
  for (let i = 1; i < xs.length; i++) if (Math.abs(xs[i] - x) < Math.abs(xs[best] - x)) best = i
  return best
}

/** Qué barras llevan fecha debajo: tantas como quepan sin pisarse (≈64 px cada una), siempre a intervalos iguales. */
export function tickIndexes(n, width) {
  if (!n || !width) return []
  const every = Math.max(1, Math.ceil(n / Math.max(1, Math.floor(width / 64))))
  const out = []
  for (let i = 0; i < n; i += every) out.push(i)
  return out
}

/** «14:00» u «22 dic» en el idioma de la interfaz; `full` añade el día de la semana o la fecha. */
export function timeLabel(ts, bucket, locale, full = false) {
  const d = new Date(ts * 1000)
  const o = bucket === 'hour'
    ? { hour: '2-digit', minute: '2-digit', ...(full ? { day: 'numeric', month: 'short' } : {}) }
    : { day: 'numeric', month: 'short', ...(full ? { weekday: 'short' } : {}) }
  return new Intl.DateTimeFormat(locale || undefined, o).format(d)
}

/** Lista de barras finas: anchura relativa al mayor, tope de filas y el resto junto en una sola línea. */
export function topRows(rows, value, max = 6) {
  const sorted = [...(rows || [])].sort((a, b) => value(b) - value(a))
  const shown = sorted.length > max ? sorted.slice(0, max - 1) : sorted
  const top = Math.max(1, ...sorted.map(value))
  const rest = sorted.slice(shown.length)
  return { rows: shown.map(r => ({ ...r, pct: Math.round((value(r) / top) * 100) })), rest: rest.length,
    restValue: rest.reduce((a, r) => a + value(r), 0) }
}

/** Variación frente al periodo anterior: en puntos si el dato ya es un porcentaje, en % si no. null sin base para comparar.
 *  `better`: 1 si conviene que suba, −1 si conviene que baje, 0 si da igual. Los cambios pequeños no llevan tono. */
export function delta(now, before, better = 0, points = false) {
  if (now == null || before == null || (!points && !before)) return null
  const v = points ? now - before : (100 * (now - before)) / before
  const n = Math.abs(v)
  return { text: `${v > 0 ? '+' : v < 0 ? '−' : ''}${n.toFixed(n < 10 ? 1 : 0)} ${points ? 'pp' : '%'}`,
    tone: !better || n < 5 ? '' : v * better > 0 ? 'good' : 'bad' }
}
